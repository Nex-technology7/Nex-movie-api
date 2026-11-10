"""Developer console API (cookie session + CSRF header). Object-level authorization: every query is scoped to principal.uid."""
from __future__ import annotations

import csv
import io
import time
from typing import Literal
from urllib.parse import urlencode

import anyio
import httpx
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import stats as st
from .access import INTERNAL_HEADER, sign_internal
from .auth import Principal, active_user
from .catalog import E_BY_PATH
from .core import ApiError, audit, new_id, now, ok, public_key, public_user, purge_user
from .security import client_ip, generate_api_key

router = APIRouter(prefix="/api/console", tags=["console"])
MAX_ACTIVE_KEYS = 25


def S(request: Request):
    return request.app.state.gw


class KeyCreate(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    expiresInDays: int | None = Field(default=None, ge=1, le=3650)


class ProfileIn(BaseModel):
    displayName: str = Field(min_length=1, max_length=60)


class PlaygroundIn(BaseModel):
    keyId: str = Field(max_length=40)
    path: str = Field(max_length=120)
    query: dict[str, str | int | float | bool] = Field(default_factory=dict, max_length=20)


def _key_stats(s, kid: str, since: float) -> dict:
    c = st.counts(s.store, since, [("keyId", "==", kid)])
    return {"requests": c["total"], "failed": c["failed"], "successful": c["total"] - c["failed"]}


@router.get("/me")
def me(request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    u = s.store.get("users", p.uid)
    n_active = s.store.count("api_keys", [("uid", "==", p.uid), ("status", "==", "active")])
    return ok(request, {"user": {**public_user(u), "identities": [{"id": i["id"], "login": i.get("login")} for i in u.get("identities", [])]},
                        "isAdmin": p.is_admin, "csrf": p.csrf, "hasPassword": bool(u.get("passwordHash")), "activeKeys": n_active, "upstream": s.upstream.health(),
                        "unlimited": True, "retentionDays": s.settings.log_retention_days})


@router.patch("/profile")
def update_profile(body: ProfileIn, request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    s.store.update("users", p.uid, {"displayName": body.displayName.strip()})
    return ok(request, public_user(s.store.get("users", p.uid)))


# ---------------------------------------------------------------- API keys
@router.get("/keys")
def list_keys(request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    since = now() - s.settings.log_retention_days * 86400
    rows = s.store.query("api_keys", [("uid", "==", p.uid)], order_by="createdAt", desc=True, limit=100)
    return ok(request, [{**public_key(k), "usage": _key_stats(s, k["id"], since)} for k in rows])


def _mint(s, uid: str, label: str, days: int | None):
    plaintext, digest, prefix = generate_api_key("live", s.settings.key_hash_pepper)
    kid = new_id("key")
    doc = {"id": kid, "uid": uid, "label": label, "prefix": prefix, "mode": "live", "hash": digest, "status": "active", "createdAt": now(),
           "lastUsedAt": None, "expiresAt": now() + days * 86400 if days else None, "revokedAt": None}
    s.store.set("api_keys", kid, doc)
    return plaintext, doc


@router.post("/keys", status_code=201)
def create_key(body: KeyCreate, request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    if s.store.count("api_keys", [("uid", "==", p.uid), ("status", "==", "active")]) >= MAX_ACTIVE_KEYS:
        raise ApiError(409, "key_limit", f"At most {MAX_ACTIVE_KEYS} active keys per account. Revoke one first.")
    plaintext, doc = _mint(s, p.uid, body.label.strip(), body.expiresInDays)
    return ok(request, {**public_key(doc), "key": plaintext, "notice": "Copy this key now. It is shown once and cannot be retrieved."}, status=201, headers={"Cache-Control": "no-store"})


def _own_key(s, uid, kid):
    k = s.store.get("api_keys", kid)
    if not k or k["uid"] != uid:  # same 404 for missing and foreign keys: no existence leak
        raise ApiError(404, "key_not_found", "Key not found.")
    return k


@router.post("/keys/{kid}/rotate")
def rotate_key(kid: str, request: Request, p: Principal = Depends(active_user)):
    """Regenerate: mint a new secret under the same name and revoke the old one immediately."""
    s = S(request)
    old = _own_key(s, p.uid, kid)
    if old["status"] != "active":
        raise ApiError(409, "key_not_active", "Only active keys can be regenerated.")
    days = max(1, int((old["expiresAt"] - now()) // 86400) or 1) if old.get("expiresAt") else None
    plaintext, doc = _mint(s, p.uid, old["label"], days)
    s.store.update("api_keys", kid, {"status": "revoked", "revokedAt": now()})
    return ok(request, {**public_key(doc), "key": plaintext, "rotatedFrom": kid}, status=201, headers={"Cache-Control": "no-store"})


@router.post("/keys/{kid}/revoke")
def revoke_key(kid: str, request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    _own_key(s, p.uid, kid)
    s.store.update("api_keys", kid, {"status": "revoked", "revokedAt": now()})
    return ok(request, public_key(s.store.get("api_keys", kid)))


@router.delete("/keys/{kid}")
def delete_key(kid: str, request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    _own_key(s, p.uid, kid)
    s.store.delete("api_keys", kid)
    return ok(request, {"deleted": kid})


@router.get("/keys/{kid}/stats")
def key_stats(kid: str, request: Request, days: int = Query(30, ge=1, le=90), p: Principal = Depends(active_user)):
    s = S(request)
    k = _own_key(s, p.uid, kid)
    days = min(days, s.settings.log_retention_days)
    rows, total, sampled = st.window_rows(s.store, now() - days * 86400, [("keyId", "==", kid)])
    return ok(request, {"key": public_key(k), **st.summarize(rows, days, now()), "requests": total, "sampled": sampled, "windowDays": days})


# ---------------------------------------------------------------- analytics & activity
@router.get("/analytics")
def analytics(request: Request, days: int = Query(30, ge=1, le=90), key_id: str | None = Query(None, max_length=40), p: Principal = Depends(active_user)):
    s = S(request)
    days = min(days, s.settings.log_retention_days)
    extra = [("uid", "==", p.uid)] + ([("keyId", "==", key_id)] if key_id else [])
    if key_id:
        _own_key(s, p.uid, key_id)
    rows, total, sampled = st.window_rows(s.store, now() - days * 86400, extra)
    c = st.counts(s.store, now() - days * 86400, extra)
    out = st.summarize(rows, days, now())
    out.update({"requests": c["total"], "failed": c["failed"], "successful": c["total"] - c["failed"], "sampled": sampled, "windowDays": days, "retentionDays": s.settings.log_retention_days,
                "errorRate": round(c["failed"] / c["total"], 4) if c["total"] else None})
    return ok(request, out)


def _safe_log(r):
    return {f: r.get(f) for f in ("ts", "route", "category", "method", "status", "durationMs", "keyPrefix", "keyId", "requestId", "maskedIp", "deviceCategory", "via", "bytes")}


@router.get("/logs")
def logs(request: Request, limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0, le=10000), status: int | None = Query(None, ge=100, le=599),
         key_id: str | None = Query(None, max_length=40), p: Principal = Depends(active_user)):
    s = S(request)
    where = [("uid", "==", p.uid)] + ([("keyId", "==", key_id)] if key_id else [])
    if status:
        where.append(("status", "==", status))
    rows = s.store.query("request_logs", where, order_by="ts", desc=True, limit=limit, offset=offset)
    return ok(request, [_safe_log(r) for r in rows], pagination={"limit": limit, "offset": offset, "returned": len(rows), "total": s.store.count("request_logs", where)})


@router.get("/usage/export.csv")
def export_csv(request: Request, days: int = Query(30, ge=1, le=90), p: Principal = Depends(active_user)):
    s = S(request)
    buf, w = io.StringIO(), None
    cols = ["ts", "route", "category", "method", "status", "durationMs", "keyPrefix", "requestId"]
    w = csv.writer(buf)
    w.writerow(cols)
    rows = s.store.query("request_logs", [("uid", "==", p.uid), ("ts", ">=", now() - days * 86400)], order_by="ts", desc=True, limit=st.SAMPLE_CAP)
    for r in rows:
        w.writerow([("'" + str(r.get(c))) if str(r.get(c, "")).startswith(("=", "+", "-", "@")) else r.get(c) for c in cols])  # CSV-injection guard
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=usage.csv", "Cache-Control": "no-store"})


@router.get("/security-events")
def my_events(request: Request, p: Principal = Depends(active_user)):
    rows = S(request).store.query("security_events", [("uid", "==", p.uid)], order_by="ts", desc=True, limit=20)
    return ok(request, [{k: r.get(k) for k in ("ts", "type", "maskedIp", "deviceCategory", "browser")} for r in rows])


# ---------------------------------------------------------------- playground (server-side, uses the selected key without ever holding its secret)
@router.post("/playground")
async def playground(body: PlaygroundIn, request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    key = await anyio.to_thread.run_sync(_own_key, s, p.uid, body.keyId)
    if key["status"] != "active":
        raise ApiError(409, "key_not_active", "That key is revoked. Choose an active key.")
    ep = E_BY_PATH.get(body.path)
    if ep is None or ep["method"] != "GET":
        raise ApiError(422, "unknown_endpoint", "Choose one of the documented endpoints.")
    if body.query.get("mode") in ("proxy", "redirect"):
        raise ApiError(422, "playground_mode", "The playground shows JSON. Use mode=json here; try proxy/redirect from your own client with curl.")
    qs = urlencode({k: str(v) for k, v in body.query.items() if v not in ("", None)})
    ip = client_ip(request.headers, request.client.host if request.client else None, s.settings.trusted_proxy_hops) or "127.0.0.1"
    headers = {INTERNAL_HEADER: sign_internal(s.internal_secret, key["id"]), "x-forwarded-for": ip, "user-agent": request.headers.get("user-agent", "playground")}
    t0 = time.perf_counter()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=request.app), base_url="http://playground.internal", timeout=s.settings.upstream_timeout + 10) as c:
        r = await c.get(body.path + (f"?{qs}" if qs else ""), headers=headers)
    ms = round((time.perf_counter() - t0) * 1000)
    try:
        payload, text = r.json(), None
    except ValueError:
        payload, text = None, r.text[:20000]
    return ok(request, {"status": r.status_code, "durationMs": ms, "contentType": r.headers.get("content-type"), "requestId": r.headers.get("x-request-id"),
                        "url": body.path + (f"?{qs}" if qs else ""), "body": payload, "text": text})


# ---------------------------------------------------------------- account
@router.get("/account/export")
def export_account(request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    u = s.store.get("users", p.uid) or {}
    data = {"profile": public_user(u), "keys": [public_key(k) for k in s.store.query("api_keys", [("uid", "==", p.uid)], limit=200)],
            "linkedGitHubAccounts": [{"id": i["id"], "login": i.get("login")} for i in (u.get("identities") or [])],
            "securityEvents": s.store.query("security_events", [("uid", "==", p.uid)], order_by="ts", desc=True, limit=200),
            "recentRequests": [_safe_log(r) for r in s.store.query("request_logs", [("uid", "==", p.uid)], order_by="ts", desc=True, limit=1000)]}
    return ok(request, data, headers={"Content-Disposition": "attachment; filename=account-export.json", "Cache-Control": "no-store"})


class Confirm(BaseModel):
    confirm: Literal["DELETE"]


@router.delete("/account")
def delete_account(body: Confirm, request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    purge_user(s, p.uid)
    audit(s, p.uid, "account.self_deleted", p.uid)  # audit entry keeps only the opaque UID
    r = ok(request, {"deleted": True})
    from .sessions import cookie_name
    r.delete_cookie(cookie_name(s.settings), path="/")
    return r

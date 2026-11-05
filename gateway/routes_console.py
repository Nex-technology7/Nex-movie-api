"""Developer console API (cookie session + CSRF header). Object-level authorization: every query is scoped to principal.uid."""
from __future__ import annotations

import csv
import io
import time
from collections import defaultdict
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .auth import Principal, active_user, current_user
from .core import ApiError, audit, effective_plan, month_reset_ts, new_id, now, ok, public_key, public_user, purge_user, security_event
from .security import client_ip, device_info, generate_api_key, mask_ip

router = APIRouter(prefix="/api/console", tags=["console"])
MAX_ACTIVE_KEYS = 10


def S(request: Request):
    return request.app.state.gw


class KeyCreate(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    mode: Literal["live", "test"] = "live"
    expiresInDays: int | None = Field(default=None, ge=1, le=730)


def _quota(s, u):
    plan = effective_plan(s.store, u)
    used = s.meter.used(u["uid"])
    return plan, {"used": used, "limit": plan["monthlyQuota"], "remaining": max(0, plan["monthlyQuota"] - used), "resetsAt": month_reset_ts()}


@router.get("/me")
def me(request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    u = s.store.get("users", p.uid)
    plan, q = _quota(s, u)
    keys = s.store.query("api_keys", [("uid", "==", p.uid), ("status", "==", "active")], limit=50)
    return ok(request, {"user": {**public_user(u), "identities": [{"id": i["id"], "login": i.get("login")} for i in u.get("identities", [])]},
                        "isAdmin": p.is_admin, "csrf": p.csrf, "hasPassword": bool(u.get("passwordHash")), "plan": plan, "quota": q, "activeKeys": len(keys), "upstream": s.upstream.health(),
                        "features": {"payments": s.payments_active(), "email": bool(s.integrations and s.integrations.active("email"))}})


@router.get("/keys")
def list_keys(request: Request, p: Principal = Depends(active_user)):
    rows = S(request).store.query("api_keys", [("uid", "==", p.uid)], order_by="createdAt", desc=True, limit=100)
    return ok(request, [public_key(k) for k in rows])


def _mint(s, uid: str, label: str, days: int | None, mode: str = "live"):
    plaintext, digest, prefix = generate_api_key(mode, s.settings.key_hash_pepper)
    kid = new_id("key")
    doc = {"id": kid, "uid": uid, "label": label, "prefix": prefix, "mode": mode, "hash": digest, "status": "active", "createdAt": now(),
           "lastUsedAt": None, "expiresAt": now() + days * 86400 if days else None, "revokedAt": None}
    s.store.set("api_keys", kid, doc)
    return plaintext, doc


@router.post("/keys", status_code=201)
def create_key(body: KeyCreate, request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    if len(s.store.query("api_keys", [("uid", "==", p.uid), ("status", "==", "active")], limit=MAX_ACTIVE_KEYS + 1)) >= MAX_ACTIVE_KEYS:
        raise ApiError(409, "key_limit", f"At most {MAX_ACTIVE_KEYS} active keys per account. Revoke one first.")
    plaintext, doc = _mint(s, p.uid, body.label.strip(), body.expiresInDays, body.mode)
    return ok(request, {**public_key(doc), "key": plaintext, "notice": "Copy this key now. It is shown once and cannot be retrieved."}, status=201,
              headers={"Cache-Control": "no-store"})


def _own_key(s, uid, kid):
    k = s.store.get("api_keys", kid)
    if not k or k["uid"] != uid:  # same 404 for missing and foreign keys: no existence leak
        raise ApiError(404, "key_not_found", "Key not found.")
    return k


@router.post("/keys/{kid}/rotate")
def rotate_key(kid: str, request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    old = _own_key(s, p.uid, kid)
    if old["status"] != "active":
        raise ApiError(409, "key_not_active", "Only active keys can be rotated.")
    days = None
    if old.get("expiresAt"):
        days = max(1, int((old["expiresAt"] - now()) // 86400) or 1)
    plaintext, doc = _mint(s, p.uid, old["label"], days, old.get("mode", "live"))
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


def _log_rows(s, uid, days, status=None, route=None, key_id=None, limit=5000, offset=0):
    where = [("uid", "==", uid), ("ts", ">=", now() - days * 86400)]
    if key_id:
        where.append(("keyId", "==", key_id))
    rows = s.store.query("request_logs", where, order_by="ts", desc=True, limit=limit, offset=offset)
    if status:
        rows = [r for r in rows if (r["status"] // 100 == status // 100 if status < 600 and status % 100 == 0 else r["status"] == status)]
    if route:
        rows = [r for r in rows if r["route"] == route]
    return rows


def _safe_log(r):
    return {f: r.get(f) for f in ("ts", "route", "method", "status", "durationMs", "units", "keyPrefix", "mode", "keyId", "requestId", "maskedIp", "deviceCategory")}


@router.get("/usage")
def usage(request: Request, days: int = Query(30, ge=1, le=90), status: int | None = Query(None, ge=100, le=599),
          route: str | None = Query(None, max_length=80), key_id: str | None = Query(None, max_length=40), p: Principal = Depends(active_user)):
    s = S(request)
    u = s.store.get("users", p.uid) or {}
    _, q = _quota(s, u) if u else (None, {})
    rows = _log_rows(s, p.uid, min(days, s.settings.log_retention_days), status, route, key_id)
    daily, by_route, by_status, by_key, by_cat = defaultdict(int), defaultdict(int), defaultdict(int), defaultdict(int), defaultdict(int)
    proxied = 0
    dur = []
    for r in rows:
        daily[time.strftime("%Y-%m-%d", time.gmtime(r["ts"]))] += 1
        by_route[r["route"]] += 1
        by_status[str(r["status"])] += 1
        by_key[r.get("keyPrefix", "?")] += 1
        by_cat[r.get("category") or "other"] += 1
        proxied += int(r.get("bytes") or 0)
        dur.append(r["durationMs"])
    errors = sum(v for k, v in by_status.items() if int(k) >= 400)
    return ok(request, {"quota": q, "retentionDays": s.settings.log_retention_days, "sampledRequests": len(rows), "truncated": len(rows) >= 5000,
                        "daily": sorted(({"date": d, "requests": n} for d, n in daily.items()), key=lambda x: x["date"]),
                        "byRoute": dict(by_route), "byCategory": dict(by_cat), "proxiedBytes": proxied, "byStatus": dict(by_status), "byKey": dict(by_key),
                        "avgDurationMs": round(sum(dur) / len(dur), 1) if dur else None, "errorRate": round(errors / len(rows), 4) if rows else None})


@router.get("/logs")
def logs(request: Request, limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0, le=10000), status: int | None = Query(None, ge=100, le=599),
         p: Principal = Depends(active_user)):
    s = S(request)
    rows = _log_rows(s, p.uid, s.settings.log_retention_days, status, limit=limit, offset=offset)
    return ok(request, [_safe_log(r) for r in rows], pagination={"limit": limit, "offset": offset, "returned": len(rows)})


@router.get("/usage/export.csv")
def export_csv(request: Request, days: int = Query(30, ge=1, le=90), p: Principal = Depends(active_user)):
    s = S(request)
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ["ts", "route", "method", "status", "durationMs", "units", "keyPrefix", "requestId"]
    w.writerow(cols)
    for r in _log_rows(s, p.uid, days):
        w.writerow([("'" + str(r.get(c))) if str(r.get(c, "")).startswith(("=", "+", "-", "@")) else r.get(c) for c in cols])  # CSV-injection guard
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=usage.csv", "Cache-Control": "no-store"})


@router.get("/security-events")
def my_events(request: Request, p: Principal = Depends(active_user)):
    rows = S(request).store.query("security_events", [("uid", "==", p.uid)], order_by="ts", desc=True, limit=20)
    return ok(request, [{k: r.get(k) for k in ("ts", "type", "maskedIp", "deviceCategory", "browser")} for r in rows])


@router.get("/account/export")
def export_account(request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    u = s.store.get("users", p.uid) or {}
    data = {"profile": public_user(u), "keys": [public_key(k) for k in s.store.query("api_keys", [("uid", "==", p.uid)], limit=200)],
            "linkedGitHubAccounts": [{"id": i["id"], "login": i.get("login")} for i in (u.get("identities") or [])],
            "planHistory": s.store.query("plan_history", [("uid", "==", p.uid)], order_by="ts", desc=True, limit=200),
            "subscription": s.store.get("subscriptions", p.uid),
            "transactions": s.store.query("transactions", [("uid", "==", p.uid)], order_by="createdAt", desc=True, limit=200),
            "securityEvents": s.store.query("security_events", [("uid", "==", p.uid)], order_by="ts", desc=True, limit=200),
            "recentRequests": [_safe_log(r) for r in _log_rows(s, p.uid, s.settings.log_retention_days, limit=1000)]}
    return ok(request, data, headers={"Content-Disposition": "attachment; filename=account-export.json", "Cache-Control": "no-store"})


class Confirm(BaseModel):
    confirm: Literal["DELETE"]


@router.delete("/account")
def delete_account(body: Confirm, request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    purge_user(s, p.uid)
    audit(s, p.uid, "account.self_deleted", p.uid)  # audit entry keeps only the opaque UID
    return ok(request, {"deleted": True})

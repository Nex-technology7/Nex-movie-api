"""Admin API. Every route depends on admin_user, which re-derives admin rights from the stored user on EVERY request.
All figures are computed from stored users, keys, request logs and system events: nothing is mocked."""
from __future__ import annotations

import time
from collections import defaultdict
from typing import Literal

import anyio
from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from . import __version__
from . import stats as st
from .auth import Principal, admin_user
from .core import ApiError, audit, now, ok, public_key, public_user, purge_user
from .media import CATEGORIES
from .oauth import is_admin
from .sessions import delete_user_sessions

router = APIRouter(prefix="/api/admin", tags=["admin"])


def S(request: Request):
    return request.app.state.gw


def _user_or_404(s, uid):
    u = s.store.get("users", uid)
    if not u:
        raise ApiError(404, "user_not_found", "User not found.")
    return u


def _log(r: dict, emails: dict | None = None) -> dict:
    out = {f: r.get(f) for f in ("ts", "route", "category", "method", "status", "durationMs", "keyPrefix", "keyId", "uid", "requestId", "maskedIp", "deviceCategory", "via", "bytes")}
    if emails is not None:
        out["email"] = emails.get(r.get("uid"))
    return out


def _emails(s, rows) -> dict:
    out = {}
    for uid in {r.get("uid") for r in rows if r.get("uid")}:
        u = s.store.get("users", uid) or {}
        out[uid] = u.get("email") or u.get("displayName") or uid
    return out


@router.get("/overview")
def overview(request: Request, days: int = Query(30, ge=1, le=90), _: Principal = Depends(admin_user)):
    s = S(request)
    t = now()
    days = min(days, s.settings.log_retention_days)
    sod = st.start_of_day(t)
    since = t - days * 86400
    users, suspended = s.store.count("users"), s.store.count("users", [("status", "==", "suspended")])
    keys, active_keys = s.store.count("api_keys"), s.store.count("api_keys", [("status", "==", "active")])
    rows, window_total, sampled = st.window_rows(s.store, since)
    c = st.counts(s.store, since)
    summary = st.summarize(rows, days, t)
    logged_in = {u["uid"] for u in s.store.query("users", [("lastLoginAt", ">=", since)], limit=5000)}
    active_uids = logged_in | {r["uid"] for r in rows if r.get("uid")}
    per_user = defaultdict(int)
    for r in rows:
        per_user[r.get("uid")] += 1
    top_users = sorted(per_user.items(), key=lambda kv: -kv[1])[:8]
    emails = _emails(s, [{"uid": u} for u, _ in top_users] + rows[:15])
    return ok(request, {
        "users": {"total": users, "active": len(active_uids), "suspended": suspended, "activeWindowDays": days},
        "keys": {"total": keys, "active": active_keys},
        "requests": {"total": s.store.count("request_logs"), "today": s.store.count("request_logs", [("ts", ">=", sod)]), "week": s.store.count("request_logs", [("ts", ">=", t - 7 * 86400)]),
                     "month": s.store.count("request_logs", [("ts", ">=", t - 30 * 86400)]), "window": c["total"], "successful": c["total"] - c["failed"], "failed": c["failed"],
                     "serverErrors": c["serverErrors"], "errorRate": round(c["failed"] / c["total"], 4) if c["total"] else None},
        "latency": {"avgMs": summary["avgDurationMs"], "p95Ms": summary["p95DurationMs"]},
        "daily": summary["daily"], "topEndpoints": summary["byRoute"][:8], "byCategory": summary["byCategory"], "byStatus": summary["byStatus"],
        "topUsers": [{"uid": u, "label": emails.get(u, u), "requests": n} for u, n in top_users],
        "recent": [_log(r, emails) for r in rows[:15]], "windowDays": days, "sampled": sampled, "sampleSize": len(rows), "retentionDays": s.settings.log_retention_days,
        "proxiedBytes": summary["proxiedBytes"], "upstream": s.upstream.health()})


# ---------------------------------------------------------------- users
@router.get("/users")
def list_users(request: Request, q: str | None = Query(None, max_length=80), status: str | None = Query(None, pattern="^(active|suspended)$"),
               limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0, le=100000), _: Principal = Depends(admin_user)):
    """Search is a prefix match on the e-mail address (indexed) or an exact user id."""
    s = S(request)
    if q:
        q = q.strip().lower()
        direct = s.store.get("users", q) or s.store.get("users", q.replace("usr_", "usr_"))
        where = [("emailLower", ">=", q), ("emailLower", "<=", q + "\uf8ff")]
        rows = [u for u in s.store.query("users", where, order_by="emailLower", limit=500) if not status or u.get("status") == status]
        if direct and direct not in rows and (not status or direct.get("status") == status):
            rows.insert(0, direct)
        total, rows = len(rows), rows[offset: offset + limit]
    else:
        where = [("status", "==", status)] if status else []
        rows = s.store.query("users", where, order_by="createdAt", desc=True, limit=limit, offset=offset)
        total = s.store.count("users", where)
    out = []
    for u in rows:
        ks = s.store.query("api_keys", [("uid", "==", u["uid"])], limit=100)
        last_used = max([k.get("lastUsedAt") or 0 for k in ks] + [0]) or None
        out.append({**public_user(u), "keys": len(ks), "activeKeys": sum(k["status"] == "active" for k in ks), "lastApiUseAt": last_used,
                    "lastActiveAt": max(u.get("lastLoginAt") or 0, last_used or 0) or None, "isAdmin": is_admin(s.settings, u)})
    return ok(request, out, pagination={"limit": limit, "offset": offset, "total": total})


@router.get("/users/{uid}")
def user_detail(uid: str, request: Request, days: int = Query(30, ge=1, le=90), _: Principal = Depends(admin_user)):
    s = S(request)
    u = _user_or_404(s, uid)
    days = min(days, s.settings.log_retention_days)
    keys = s.store.query("api_keys", [("uid", "==", uid)], order_by="createdAt", desc=True, limit=100)
    since = now() - days * 86400
    rows, total, sampled = st.window_rows(s.store, since, [("uid", "==", uid)])
    summary = st.summarize(rows, days, now())
    last_used = max([k.get("lastUsedAt") or 0 for k in keys] + [0]) or None
    return ok(request, {"user": {**public_user(u), "identities": [{"id": i["id"], "login": i.get("login")} for i in u.get("identities", [])], "hasPassword": bool(u.get("passwordHash")),
                                 "isAdmin": is_admin(s.settings, u), "lastApiUseAt": last_used},
                        "keys": [{**public_key(k), "usage": st.counts(s.store, since, [("keyId", "==", k["id"])])} for k in keys],
                        "stats": {**summary, "requests": total, "sampled": sampled, "windowDays": days},
                        "recent": [_log(r) for r in rows[:25]],
                        "securityEvents": [{k: r.get(k) for k in ("ts", "type", "maskedIp", "deviceCategory", "browser")} for r in s.store.query("security_events", [("uid", "==", uid)], order_by="ts", desc=True, limit=15)]})


@router.post("/users/{uid}/suspend")
def suspend(uid: str, request: Request, admin: Principal = Depends(admin_user)):
    s = S(request)
    u = _user_or_404(s, uid)
    if uid == admin.uid:
        raise ApiError(409, "self_action", "You cannot suspend your own account.")
    if is_admin(s.settings, u):
        raise ApiError(409, "admin_account", "Remove administrator rights before suspending this account.")
    s.store.update("users", uid, {"status": "suspended", "suspendedAt": now()})
    delete_user_sessions(s.store, uid)   # signed-out immediately; API keys stop working because api_ctx checks account status on every request
    audit(s, admin.uid, "user.suspended", uid)
    return ok(request, public_user(s.store.get("users", uid)))


@router.post("/users/{uid}/reactivate")
def reactivate(uid: str, request: Request, admin: Principal = Depends(admin_user)):
    s = S(request)
    _user_or_404(s, uid)
    s.store.update("users", uid, {"status": "active", "suspendedAt": None})
    audit(s, admin.uid, "user.reactivated", uid)
    return ok(request, public_user(s.store.get("users", uid)))


@router.post("/users/{uid}/keys/{kid}/revoke")
def revoke_user_key(uid: str, kid: str, request: Request, admin: Principal = Depends(admin_user)):
    s = S(request)
    k = s.store.get("api_keys", kid)
    if not k or k["uid"] != uid:
        raise ApiError(404, "key_not_found", "Key not found.")
    s.store.update("api_keys", kid, {"status": "revoked", "revokedAt": now()})
    audit(s, admin.uid, "key.revoked_by_admin", uid, {"keyId": kid})
    return ok(request, public_key(s.store.get("api_keys", kid)))


@router.post("/users/{uid}/reset-password")
def reset_password(uid: str, request: Request, admin: Principal = Depends(admin_user)):
    """There is no e-mail reset (no mail dependency). An administrator can issue a one-time temporary password, shown once; every session of
    that user is revoked and the user should change it at once under Settings."""
    import secrets as _s

    from . import passwords as pw
    s = S(request)
    u = _user_or_404(s, uid)
    temp = _s.token_urlsafe(12)
    s.store.update("users", uid, {"passwordHash": pw.hash_password(temp), "passwordChangedAt": now()})
    delete_user_sessions(s.store, uid)
    audit(s, admin.uid, "user.password_reset_by_admin", uid)
    return ok(request, {"uid": uid, "email": u.get("email"), "temporaryPassword": temp}, headers={"Cache-Control": "no-store"})


class Confirm(BaseModel):
    confirmEmail: str


@router.delete("/users/{uid}")
def delete_user(uid: str, body: Confirm, request: Request, admin: Principal = Depends(admin_user)):
    s = S(request)
    u = _user_or_404(s, uid)
    if uid == admin.uid:
        raise ApiError(409, "self_action", "Administrators cannot delete their own account here.")
    if body.confirmEmail.strip().lower() != (u.get("email") or "").lower():
        raise ApiError(422, "confirmation_mismatch", "Type the user's email to confirm deletion.")
    purge_user(s, uid)
    audit(s, admin.uid, "user.deleted", uid, {})  # audit keeps opaque UID only
    return ok(request, {"deleted": uid})


class RoleIn(BaseModel):
    role: Literal["admin", "user"]


@router.post("/users/{uid}/role")
def set_role(uid: str, body: RoleIn, request: Request, admin: Principal = Depends(admin_user)):
    """Promote/demote stored role. Admins configured through ADMIN_GITHUB_IDS/LOGINS can only be changed in the environment."""
    s = S(request)
    u = _user_or_404(s, uid)
    if uid == admin.uid:
        raise ApiError(409, "self_action", "You cannot change your own role.")
    if body.role == "user" and is_admin(s.settings, {**u, "role": None}):
        raise ApiError(409, "env_admin", "This administrator is configured through environment variables; remove them there.")
    s.store.update("users", uid, {"role": body.role if body.role == "admin" else None})
    audit(s, admin.uid, f"user.role_{body.role}", uid, {})
    return ok(request, {"uid": uid, "role": body.role})


# ---------------------------------------------------------------- API management
@router.get("/endpoints")
def endpoints(request: Request, days: int = Query(7, ge=1, le=90), _: Principal = Depends(admin_user)):
    """Per-endpoint volume, error rate and latency (avg and p95) from request logs; `failing` lists endpoints whose error rate is >= 20%."""
    s = S(request)
    days = min(days, s.settings.log_retention_days)
    rows, total, sampled = st.window_rows(s.store, now() - days * 86400)
    by = defaultdict(list)
    for r in rows:
        by[r["route"]].append(r)
    out = []
    for route, rs in by.items():
        d = sorted(x.get("durationMs") or 0 for x in rs)
        errs = sum(x["status"] >= 400 for x in rs)
        server = sum(x["status"] >= 500 for x in rs)
        out.append({"route": route, "category": rs[0].get("category"), "count": len(rs), "errors": errs, "serverErrors": server, "errorRate": round(errs / len(rs), 4),
                    "avgMs": round(sum(d) / len(d), 1), "p95Ms": st.percentile(d, 0.95)})
    out.sort(key=lambda x: -x["count"])
    return ok(request, {"endpoints": out, "failing": [e for e in out if e["errorRate"] >= 0.2 and e["count"] >= 5], "windowDays": days, "sampled": sampled, "requests": total})


@router.get("/logs")
def request_logs(request: Request, limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0, le=100000), status: int | None = Query(None, ge=100, le=599),
                 failed: bool = False, category: str | None = Query(None, max_length=20), uid: str | None = Query(None, max_length=40), key_id: str | None = Query(None, max_length=40),
                 days: int = Query(7, ge=1, le=90), _: Principal = Depends(admin_user)):
    s = S(request)
    where = [("ts", ">=", now() - days * 86400)]
    if status:
        where.append(("status", "==", status))
    if failed:
        where.append(("status", ">=", 400))
    if category in CATEGORIES:
        where.append(("category", "==", category))
    if uid:
        where.append(("uid", "==", uid))
    if key_id:
        where.append(("keyId", "==", key_id))
    rows = s.store.query("request_logs", where, order_by="ts", desc=True, limit=limit, offset=offset)
    return ok(request, [_log(r, _emails(s, rows)) for r in rows], pagination={"limit": limit, "offset": offset, "total": s.store.count("request_logs", where)})


@router.get("/errors")
def errors(request: Request, days: int = Query(7, ge=1, le=90), _: Principal = Depends(admin_user)):
    """Failed requests grouped by endpoint and status, newest first, with the latest occurrences."""
    s = S(request)
    rows = s.store.query("request_logs", [("ts", ">=", now() - days * 86400), ("status", ">=", 400)], order_by="ts", desc=True, limit=st.SAMPLE_CAP)
    g = defaultdict(lambda: {"count": 0, "lastAt": 0, "requestId": None})
    for r in rows:
        x = g[(r["route"], r["status"])]
        x["count"] += 1
        if r["ts"] > x["lastAt"]:
            x["lastAt"], x["requestId"] = r["ts"], r.get("requestId")
    groups = sorted(({"route": k[0], "status": k[1], **v} for k, v in g.items()), key=lambda x: -x["count"])
    return ok(request, {"groups": groups[:50], "recent": [_log(r, _emails(s, rows[:20])) for r in rows[:20]], "windowDays": days, "total": len(rows)})


@router.get("/streams")
def streams(request: Request, days: int = Query(7, ge=1, le=90), _: Principal = Depends(admin_user)):
    """Streaming and download monitoring: volume by category, success rate, relayed bytes and latest requests."""
    s = S(request)
    since = now() - days * 86400
    out = {}
    for cat in ("stream", "download"):
        c = st.counts(s.store, since, [("category", "==", cat)])
        rows = s.store.query("request_logs", [("ts", ">=", since), ("category", "==", cat)], order_by="ts", desc=True, limit=2000)
        out[cat] = {"requests": c["total"], "failed": c["failed"], "successRate": round(1 - c["failed"] / c["total"], 4) if c["total"] else None,
                    "relayedBytes": sum(int(r.get("bytes") or 0) for r in rows), "avgMs": round(sum(r["durationMs"] for r in rows) / len(rows), 1) if rows else None,
                    "recent": [_log(r, _emails(s, rows[:15])) for r in rows[:15]]}
    return ok(request, {**out, "windowDays": days})


# ---------------------------------------------------------------- system
@router.get("/system")
def system(request: Request, _: Principal = Depends(admin_user)):
    s = S(request)
    t0 = time.perf_counter()
    db = {"configured": s.settings.database_configured, "backend": type(s.store).__name__, "status": "connected"}
    try:
        s.store.ping()
        db["latencyMs"] = round((time.perf_counter() - t0) * 1000, 1)
    except Exception:
        db["status"] = "unreachable"
    events = s.store.query("system_events", order_by="ts", desc=True, limit=25)
    audit_rows = s.store.query("audit_logs", order_by="ts", desc=True, limit=15)
    return ok(request, {"api": {"status": "operational", "version": __version__, "uptimeSeconds": int(now() - s.started_at), "environment": s.settings.env},
                        "database": db, "upstream": s.upstream.stats(), "cache": s.cache.stats() if s.cache else None,
                        "app": {"githubSignIn": s.settings.github_configured, "emailPasswordSignIn": True, "abuseBurstPerKeyPerMinute": s.settings.abuse_burst_per_key,
                                "logRetentionDays": s.settings.log_retention_days},
                        "events": events, "audit": audit_rows})


@router.get("/upstream")
async def upstream(request: Request, probe: bool = True, _: Principal = Depends(admin_user)):
    s = S(request)
    mirrors = await s.upstream.probe_mirrors(force=True) if probe else []
    return ok(request, {"stats": s.upstream.stats(), "mirrors": mirrors})

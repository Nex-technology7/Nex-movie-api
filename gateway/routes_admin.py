"""Admin API. Every route depends on admin_user, which re-derives admin rights from the stored user on EVERY request."""
from __future__ import annotations

import anyio
from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from .auth import Principal, admin_user
from .billing import _set_status, process_transaction, public_txn, refund_transaction
from .core import ApiError, audit, effective_plan, new_id, now, ok, public_key, public_user, purge_user
from .integrations import SPECS
from .media import CATEGORIES
from .proxy import feature_enabled
from .oauth import is_admin
from .plans import EDITABLE_FIELDS, ENTITLEMENT_KEYS, PLAN_IDS
from .sessions import delete_user_sessions
from .security import MAC_NOTICE

router = APIRouter(prefix="/api/admin", tags=["admin"])


def S(request: Request):
    return request.app.state.gw


def _user_or_404(s, uid):
    u = s.store.get("users", uid)
    if not u:
        raise ApiError(404, "user_not_found", "User not found.")
    return u


@router.get("/users")
def list_users(request: Request, q: str | None = Query(None, max_length=80), status: str | None = Query(None, pattern="^(active|suspended)$"),
               plan: str | None = Query(None, pattern="^(free|starter|pro|business)$"), limit: int = Query(25, ge=1, le=100),
               offset: int = Query(0, ge=0, le=100000), _: Principal = Depends(admin_user)):
    """Search uses ONE range filter on emailLower (auto-indexed); status/plan then filter in memory. Without a search term the
    equality filters + createdAt ordering are served by the SQL expression indexes in store.py."""
    s = S(request)
    if q:
        q = q.strip().lower()
        where = [("emailLower", ">=", q), ("emailLower", "<=", q + "\uf8ff")]
        rows = [u for u in s.store.query("users", where, order_by="emailLower", limit=500)
                if (not status or u.get("status") == status) and (not plan or u.get("planId") == plan)]
        total, rows = len(rows), rows[offset: offset + limit]
    else:
        where = ([("status", "==", status)] if status else []) + ([("planId", "==", plan)] if plan else [])
        rows = s.store.query("users", where, order_by="createdAt", desc=True, limit=limit, offset=offset)
        total = s.store.count("users", where)
    out = [{**public_user(u), "usedThisMonth": s.meter.used(u["uid"])} for u in rows]
    return ok(request, out, pagination={"limit": limit, "offset": offset, "total": total})


@router.get("/users/{uid}")
def user_detail(uid: str, request: Request, _: Principal = Depends(admin_user)):
    s = S(request)
    u = _user_or_404(s, uid)
    plan = effective_plan(s.store, u)
    keys = s.store.query("api_keys", [("uid", "==", uid)], order_by="createdAt", desc=True, limit=100)
    logs = s.store.query("request_logs", [("uid", "==", uid)], order_by="ts", desc=True, limit=25)
    return ok(request, {
        "user": public_user(u), "plan": plan,
        "quota": {"used": s.meter.used(uid), "limit": plan["monthlyQuota"]},
        "subscription": s.store.get("subscriptions", uid),
        "transactions": [public_txn(t) for t in s.store.query("transactions", [("uid", "==", uid)], order_by="createdAt", desc=True, limit=25)],
        "activeKeyCount": sum(1 for k in keys if k["status"] == "active"), "keys": [public_key(k) for k in keys],
        "recentRequests": [{f: r.get(f) for f in ("ts", "route", "status", "durationMs", "keyPrefix", "maskedIp", "deviceCategory")} for r in logs],
        "securityEvents": s.store.query("security_events", [("uid", "==", uid)], order_by="ts", desc=True, limit=25),
        "planHistory": s.store.query("plan_history", [("uid", "==", uid)], order_by="ts", desc=True, limit=50),
        "identities": [{"id": i["id"], "login": i.get("login")} for i in u.get("identities", [])], "isAdminUser": is_admin(s.settings, u),
        "macAddress": MAC_NOTICE})


def _simple(action):
    def handler(uid: str, request: Request, admin: Principal = Depends(admin_user)):
        s = S(request)
        u = _user_or_404(s, uid)
        if uid == admin.uid and action in ("suspend", "revoke-keys"):
            raise ApiError(409, "self_action", "Administrators cannot do this to their own account.")
        if action == "suspend":
            s.store.update("users", uid, {"status": "suspended"})
            delete_user_sessions(s.store, uid)
        elif action == "reactivate":
            s.store.update("users", uid, {"status": "active"})
        elif action == "revoke-keys":
            for k in s.store.query("api_keys", [("uid", "==", uid), ("status", "==", "active")], limit=500):
                s.store.update("api_keys", k["id"], {"status": "revoked", "revokedAt": now()})
        elif action == "revoke-sessions":
            delete_user_sessions(s.store, uid)
        audit(s, admin.uid, f"user.{action}", uid, {"email": u.get("email")})
        return ok(request, {"uid": uid, "action": action})
    return handler


for _a in ("suspend", "reactivate", "revoke-keys", "revoke-sessions"):
    router.add_api_route(f"/users/{{uid}}/{_a}", _simple(_a), methods=["POST"], name=f"admin_{_a}")


class PlanAssign(BaseModel):
    planId: str
    expiresAt: float | None = None
    quotaOverride: int | None = Field(default=None, ge=1, le=100_000_000)
    reason: str | None = Field(default=None, max_length=200)


@router.put("/users/{uid}/plan")
def assign_plan(uid: str, body: PlanAssign, request: Request, admin: Principal = Depends(admin_user)):
    s = S(request)
    u = _user_or_404(s, uid)
    if body.planId not in PLAN_IDS or not s.store.get("plans", body.planId):
        raise ApiError(422, "unknown_plan", "planId must be one of the four seeded plans.")
    if body.expiresAt and body.expiresAt < now():
        raise ApiError(422, "bad_expiry", "expiresAt must be in the future.")
    s.store.update("users", uid, {"planId": body.planId, "planSource": "manual" if body.planId != "free" else "none", "planExpiresAt": body.expiresAt, "quotaOverride": body.quotaOverride})
    s.store.set("plan_history", new_id("ph"), {"uid": uid, "from": u.get("planId"), "to": body.planId, "expiresAt": body.expiresAt, "source": "manual",
                                               "quotaOverride": body.quotaOverride, "by": admin.uid, "reason": body.reason, "ts": now()})
    audit(s, admin.uid, "user.plan_assigned", uid, {"from": u.get("planId"), "to": body.planId, "quotaOverride": body.quotaOverride})
    return ok(request, public_user(s.store.get("users", uid)))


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
    audit(s, admin.uid, "user.deleted", uid, {})  # audit keeps opaque UID only (retention policy)
    return ok(request, {"deleted": uid})


@router.get("/plans")
def list_plans(request: Request, _: Principal = Depends(admin_user)):
    return ok(request, sorted(S(request).store.query("plans", limit=10), key=lambda p: p["order"]))


class PlanEdit(BaseModel):
    name: str | None = Field(default=None, max_length=40)
    priceMonthly: float | None = Field(default=None, ge=0, le=100000)
    currency: str | None = Field(default=None, pattern="^[A-Z]{3}$")
    monthlyQuota: int | None = Field(default=None, ge=0, le=1_000_000_000)
    requestsPerMinute: int | None = Field(default=None, ge=1, le=100000)
    concurrency: int | None = Field(default=None, ge=1, le=1000)
    periodDays: int | None = Field(default=None, ge=1, le=366)
    maxResolution: int | None = Field(default=None, ge=144, le=4320)
    entitlements: dict[str, bool] | None = None
    features: list[str] | None = Field(default=None, max_length=12)
    description: str | None = Field(default=None, max_length=200)
    available: bool | None = None


@router.put("/plans/{plan_id}")
def edit_plan(plan_id: str, body: PlanEdit, request: Request, admin: Principal = Depends(admin_user)):
    s = S(request)
    if plan_id not in PLAN_IDS:
        raise ApiError(404, "plan_not_found", "Only the four default plans exist.")
    changes = {k: v for k, v in body.model_dump().items() if v is not None and k in EDITABLE_FIELDS}
    if "entitlements" in changes:
        if set(changes["entitlements"]) - ENTITLEMENT_KEYS:
            raise ApiError(422, "unknown_entitlement", f"Allowed entitlements: {sorted(ENTITLEMENT_KEYS)}")
        changes["entitlements"] = {**(s.store.get("plans", plan_id).get("entitlements") or {}), **changes["entitlements"]}
    s.store.update("plans", plan_id, changes)
    audit(s, admin.uid, "plan.edited", plan_id, changes)
    return ok(request, s.store.get("plans", plan_id))


@router.get("/audit")
def audit_log(request: Request, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=100000), _: Principal = Depends(admin_user)):
    rows = S(request).store.query("audit_logs", order_by="ts", desc=True, limit=limit, offset=offset)
    return ok(request, rows, pagination={"limit": limit, "offset": offset, "returned": len(rows)})


@router.get("/analytics")
def analytics(request: Request, hours: int = Query(24, ge=1, le=720), _: Principal = Depends(admin_user)):
    s = S(request)
    since = [("ts", ">=", now() - hours * 3600)]
    total = s.store.count("request_logs", since)
    server_err = s.store.count("request_logs", [("statusClass", "==", 5)] + since)
    client_err = s.store.count("request_logs", [("statusClass", "==", 4)] + since)
    return ok(request, {"windowHours": hours, "users": s.store.count("users"), "suspendedUsers": s.store.count("users", [("status", "==", "suspended")]),
                        "requests": total, "serverErrors": server_err, "clientErrors": client_err,
                        "errorRate": round((server_err + client_err) / total, 4) if total else None,
                        "byCategory": {c: {"requests": s.store.count("request_logs", [("category", "==", c)] + since),
                                           "errors": s.store.count("request_logs", [("category", "==", c), ("statusClass", "==", 5)] + since) + s.store.count("request_logs", [("category", "==", c), ("statusClass", "==", 4)] + since)}
                                       for c in CATEGORIES},
                        "planDistribution": {pid: s.store.count("users", [("planId", "==", pid)]) for pid in sorted(PLAN_IDS)},
                        "activeKeys": s.store.count("api_keys", [("status", "==", "active")]),
                        "payments": {"configured": s.payments_active(), "successful": s.store.count("transactions", [("status", "==", "successful")]),
                                     "needsReview": s.store.count("transactions", [("status", "==", "needs_review")]), "pending": s.store.count("transactions", [("status", "==", "pending")])},
                        "upstream": {"status": s.upstream.health(), "lastOkAt": s.upstream.last_ok, "lastErrorAt": s.upstream.last_error}})


@router.get("/transactions")
def list_transactions(request: Request, status: str | None = Query(None, pattern="^(pending|successful|failed|needs_review|refunded)$"), uid: str | None = Query(None, max_length=128),
                      limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0, le=100000), _: Principal = Depends(admin_user)):
    s = S(request)
    where = ([("uid", "==", uid)] if uid else []) + ([("status", "==", status)] if status else [])
    rows = s.store.query("transactions", where, order_by="createdAt", desc=True, limit=limit, offset=offset)
    return ok(request, [{**public_txn(t), "uid": t["uid"], "email": t.get("email"), "flwTransactionId": t.get("flwTransactionId")} for t in rows],
              pagination={"limit": limit, "offset": offset, "total": s.store.count("transactions", where)})


@router.post("/transactions/{tx_ref}/reverify")
async def reverify(tx_ref: str, request: Request, admin: Principal = Depends(admin_user)):
    s = S(request)
    t = await anyio.to_thread.run_sync(s.store.get, "transactions", tx_ref)
    if not t:
        raise ApiError(404, "transaction_not_found", "Transaction not found.")
    if t["status"] == "needs_review":  # explicit admin decision to re-evaluate a held payment
        await anyio.to_thread.run_sync(_set_status, s.store, tx_ref, ("needs_review",), "pending", None)
    res = await process_transaction(s, tx_ref, None, actor=f"admin_{admin.uid}")
    audit(s, admin.uid, "payment.reverified", tx_ref, res)
    return ok(request, res)


class RefundIn(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


@router.post("/transactions/{tx_ref}/record-refund")
def record_refund(tx_ref: str, body: RefundIn, request: Request, admin: Principal = Depends(admin_user)):
    """Record a refund/chargeback issued in the Flutterwave dashboard; removes the entitlement it granted. NOT automatic."""
    return ok(request, public_txn(refund_transaction(S(request), tx_ref, admin.uid, body.reason)))


class RoleIn(BaseModel):
    role: str = Field(pattern="^(admin|user)$")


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


# ---------------- optional integrations (Admin > Integrations) ----------------
class IntegrationSave(BaseModel):
    values: dict[str, str] = Field(default_factory=dict, max_length=10)
    clear: list[str] = Field(default_factory=list, max_length=10)


class EnableIn(BaseModel):
    enabled: bool


def _integ(request, key):
    if key not in SPECS:
        raise ApiError(404, "unknown_integration", "Unknown integration.")
    return S(request).integrations


@router.get("/integrations")
def integrations(request: Request, _: Principal = Depends(admin_user)):
    s = S(request)
    return ok(request, {"integrations": s.integrations.status(), "core": {
        "database": "connected" if s.store is not None else "not configured", "github": "configured" if s.settings.github_configured else "not configured",
        "adminsConfiguredInEnv": bool(s.settings.admin_github_ids or s.settings.admin_github_logins), "publicBaseUrl": s.settings.public_base_url or None}})


@router.put("/integrations/{key}")
def save_integration(key: str, body: IntegrationSave, request: Request, admin: Principal = Depends(admin_user)):
    m = _integ(request, key)
    m.save(key, body.values, body.clear, admin.uid)  # secrets are encrypted at rest and never returned
    audit(S(request), admin.uid, "integration.saved", key, {"fields": sorted(k for k, v in body.values.items() if v.strip()), "cleared": body.clear})
    return ok(request, m.status_one(key))


@router.post("/integrations/{key}/test")
def test_integration(key: str, request: Request, admin: Principal = Depends(admin_user)):
    m = _integ(request, key)
    res = m.test(key)
    audit(S(request), admin.uid, "integration.tested", key, {"ok": res["ok"]})
    return ok(request, {**res, "status": m.status_one(key)})


@router.post("/integrations/{key}/enable")
def enable_integration(key: str, body: EnableIn, request: Request, admin: Principal = Depends(admin_user)):
    m = _integ(request, key)
    out = m.set_enabled(key, body.enabled, admin.uid)  # refuses to enable when credentials are missing or fail validation
    audit(S(request), admin.uid, "integration.enabled" if body.enabled else "integration.disabled", key, {})
    return ok(request, out)


@router.post("/integrations/email/send-test")
def send_test_email(request: Request, admin: Principal = Depends(admin_user)):
    s = S(request)
    if not s.integrations.active("email"):
        raise ApiError(409, "integration_inactive", "Enable the email integration first (Admin > Integrations).")
    to = (s.store.get("users", admin.uid) or {}).get("email")
    if not to:
        raise ApiError(409, "no_email", "Your account has no verified email address.")
    if not s.mailer.send(to, "Nex Movie API test email", "If you can read this, email delivery works."):
        raise ApiError(502, "send_failed", "The email provider rejected the message. Check EMAIL_FROM and your verified domain.")
    return ok(request, {"sentTo": to})


# ---------------- feature switches (no credentials involved; OFF by default) ----------------
FEATURES = {"media_proxy": "Proxy streaming/downloads through this server (uses server bandwidth). Also requires the plan entitlement `proxy`."}


class FeatureIn(BaseModel):
    enabled: bool


@router.get("/features")
def features(request: Request, _: Principal = Depends(admin_user)):
    s = S(request)
    return ok(request, [{"key": k, "description": d, "enabled": feature_enabled(s.store, k),
                         "limits": {"perRequestBytes": s.settings.proxy_max_bytes_per_request, "dailyBytesPerAccount": s.settings.proxy_daily_bytes_per_account,
                                    "concurrentPerAccount": s.settings.proxy_concurrent_per_account}} for k, d in FEATURES.items()])


@router.put("/features/{key}")
def set_feature(key: str, body: FeatureIn, request: Request, admin: Principal = Depends(admin_user)):
    if key not in FEATURES:
        raise ApiError(404, "unknown_feature", "Unknown feature.")
    s = S(request)
    s.store.set("settings", f"feature_{key}", {"enabled": body.enabled, "updatedAt": now(), "updatedBy": admin.uid})
    audit(s, admin.uid, "feature.enabled" if body.enabled else "feature.disabled", key, {})
    return ok(request, {"key": key, "enabled": body.enabled})

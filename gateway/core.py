"""Shared state, errors, envelopes, plan resolution, audit helpers."""
from __future__ import annotations

import hashlib
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable

from fastapi import Request
from fastapi.responses import JSONResponse

from .config import Settings
from .plans import DEFAULT_PLAN_ID


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None, headers: dict | None = None):
        self.status, self.code, self.message, self.details, self.headers = status, code, message, details, headers or {}


@dataclass
class AppState:
    """Everything is optional at construction: a missing database/integration never prevents the app from starting."""
    settings: Settings
    store: Any = None                 # None => setup-required mode (public site still works)
    upstream: Any = None
    github: Any = None
    integrations: Any = None
    mailer: Any = None
    flw_override: Any = None          # tests inject a fake Flutterwave client
    meter_override: Any = None        # tests may inject a meter
    db_error: str | None = None
    _redis: Any = None
    _redis_url: str | None = None

    def flw(self):
        """Flutterwave client built from the CURRENT integration config; None unless the integration is active."""
        if self.flw_override is not None:
            return self.flw_override if (self.integrations is None or self.integrations.active("flutterwave")) else None
        if self.integrations is None or not self.integrations.active("flutterwave"):
            return None
        from .billing import FlutterwaveClient
        return FlutterwaveClient(self.integrations.config("flutterwave"))

    def payments_active(self) -> bool:
        return self.flw() is not None

    @property
    def meter(self):
        from .meter import RedisMeter, StoreMeter
        if self.meter_override is not None:
            return self.meter_override
        if self.integrations is not None and self.integrations.active("redis"):
            url = self.integrations.config("redis").get("REDIS_URL")
            try:
                if self._redis is None or self._redis_url != url:
                    self._redis, self._redis_url = RedisMeter(url), url
                return self._redis
            except Exception:
                pass  # fall back to the database meter
        return StoreMeter(self.store)


def now() -> float:
    return time.time()


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def request_id(request: Request) -> str:
    return getattr(request.state, "request_id", None) or uuid.uuid4().hex[:16]


def ok(request: Request, data: Any, status: int = 200, pagination: dict | None = None, headers: dict | None = None):
    meta = {"requestId": request_id(request)}
    if pagination:
        meta["pagination"] = pagination
    return JSONResponse({"success": True, "data": data, "meta": meta}, status_code=status, headers=headers)


def err_response(request: Request, e: ApiError):
    body = {"success": False, "error": {"code": e.code, "message": e.message}, "meta": {"requestId": request_id(request)}}
    if e.details is not None:
        body["error"]["details"] = e.details
    return JSONResponse(body, status_code=e.status, headers=e.headers)


def record_failure(state: AppState, bucket: str, ip: str, limit: int = 30, window: int = 60):
    """Count a FAILED authentication attempt in a SHARED (database) counter keyed by a hash of the client IP, so brute-force
    protection holds across instances. Valid traffic never touches this. Raises 429 once the limit is exceeded."""
    key = f"{bucket}_{hashlib.sha256((ip or '?').encode()).hexdigest()[:20]}_{int(now() // window)}"
    allowed, _ = state.store.incr("authfail", key, "n", 1, limit, {"expireAt": now() + 3600})
    if not allowed:
        raise ApiError(429, "too_many_failed_attempts", "Too many failed attempts. Try again shortly.", headers={"Retry-After": str(window)})


def month_key(ts: float | None = None) -> str:
    return time.strftime("%Y%m", time.gmtime(ts or now()))


def month_reset_ts(ts: float | None = None) -> int:
    g = time.gmtime(ts or now())
    y, m = (g.tm_year + 1, 1) if g.tm_mon == 12 else (g.tm_year, g.tm_mon + 1)
    import calendar

    return calendar.timegm((y, m, 1, 0, 0, 0))


def effective_plan(store, user: dict) -> dict:
    """Plan expiry downgrades to Free at read time. Per-user quota override applies to monthly quota only."""
    pid = user.get("planId") or DEFAULT_PLAN_ID
    exp = user.get("planExpiresAt")
    expired = bool(exp and exp < now())
    if expired:
        pid = DEFAULT_PLAN_ID
    plan = store.get("plans", pid) or store.get("plans", DEFAULT_PLAN_ID)
    plan = dict(plan)
    override = None if expired else user.get("quotaOverride")
    if override:
        plan["monthlyQuota"] = int(override)
    plan["expired"] = expired
    return plan


def audit(state: AppState, actor: str, action: str, target: str | None, meta: dict | None = None):
    state.store.set("audit_logs", new_id("aud"), {"actor": actor, "action": action, "target": target, "ts": now(), "meta": meta or {}})


def security_event(state: AppState, uid: str, kind: str, masked_ip: str, device: dict):
    state.store.set("security_events", new_id("sec"), {"uid": uid, "type": kind, "ts": now(), "maskedIp": masked_ip, **device})


def public_key(k: dict) -> dict:
    """Key metadata safe to show; never includes the hash or plaintext."""
    return {f: k.get(f) for f in ("id", "label", "prefix", "mode", "status", "createdAt", "lastUsedAt", "expiresAt", "revokedAt")}


def public_user(u: dict) -> dict:
    return {f: u.get(f) for f in ("uid", "email", "emailVerified", "displayName", "photoURL", "role", "planId", "planSource", "planExpiresAt", "quotaOverride",
                                  "status", "createdAt", "lastLoginAt", "lastMaskedIp", "lastDeviceCategory", "lastBrowser")}


def purge_user(state: AppState, uid: str):
    """Delete personal data. Payment records are RETAINED for accounting but stripped of the email address."""
    for col in ("api_keys", "request_logs", "security_events", "plan_history", "sessions"):
        state.store.delete_where(col, [("uid", "==", uid)])
    u = state.store.get("users", uid) or {}
    for i in u.get("identities", []):
        state.store.delete("identities", f"gh_{i['id']}")
    for t in state.store.query("transactions", [("uid", "==", uid)], limit=500):
        state.store.update("transactions", t["txRef"], {"email": None, "uidDeleted": True})
    for col in ("subscriptions", "meters", "users"):
        state.store.delete(col, uid)

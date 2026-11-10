"""Shared state, errors, envelopes and audit helpers."""
from __future__ import annotations

import hashlib
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

from .config import Settings


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None, headers: dict | None = None):
        self.status, self.code, self.message, self.details, self.headers = status, code, message, details, headers or {}


@dataclass
class AppState:
    """Everything is optional at construction: a missing database never prevents the app from starting."""
    settings: Settings
    store: Any = None                 # None => setup-required mode (public site still works)
    upstream: Any = None
    github: Any = None
    cache: Any = None                 # in-process TTL cache for catalogue data
    limiter: Any = None               # in-process anti-abuse limiter
    db_error: str | None = None
    started_at: float = 0.0
    internal_secret: str = ""         # per-process secret for the playground's in-process calls (never leaves the server)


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


def audit(state: AppState, actor: str, action: str, target: str | None, meta: dict | None = None):
    state.store.set("audit_logs", new_id("aud"), {"actor": actor, "action": action, "target": target, "ts": now(), "meta": meta or {}})


def system_event(state: AppState, level: str, kind: str, message: str):
    """Operational events shown in Admin > System (startup, migrations, database/upstream state changes). No personal data."""
    try:
        if state.store is not None:
            state.store.set("system_events", new_id("evt"), {"level": level, "kind": kind, "message": message[:300], "ts": now(), "expireAt": now() + 30 * 86400})
    except Exception:  # an event must never break a request
        pass


def security_event(state: AppState, uid: str, kind: str, masked_ip: str, device: dict):
    state.store.set("security_events", new_id("sec"), {"uid": uid, "type": kind, "ts": now(), "maskedIp": masked_ip, **device})


def public_key(k: dict) -> dict:
    """Key metadata safe to show; never includes the hash or plaintext."""
    return {f: k.get(f) for f in ("id", "label", "prefix", "mode", "status", "createdAt", "lastUsedAt", "expiresAt", "revokedAt")}


def public_user(u: dict) -> dict:
    return {f: u.get(f) for f in ("uid", "email", "emailVerified", "displayName", "photoURL", "role", "status", "createdAt", "lastLoginAt", "lastMaskedIp",
                                  "lastDeviceCategory", "lastBrowser")}


def purge_user(state: AppState, uid: str):
    """Delete personal data: keys, request logs, security events, sessions, identities and the account itself."""
    for col in ("api_keys", "request_logs", "security_events", "sessions"):
        state.store.delete_where(col, [("uid", "==", uid)])
    u = state.store.get("users", uid) or {}
    for i in u.get("identities", []):
        state.store.delete("identities", f"gh_{i['id']}")
    if u.get("emailLower"):
        state.store.delete("emails", u["emailLower"])
    state.store.delete("users", uid)

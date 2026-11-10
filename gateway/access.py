"""API-key authentication for /api/v1/*. Keys are accepted as `X-API-Key: <key>` or `Authorization: Bearer <key>` (never in the query string).
Every request is looked up in the database (no auth caching), so revoking a key or suspending an account takes effect immediately.
There are NO plans, quotas, credits or resolution caps: every active key can use every endpoint. The only limits are infrastructure
anti-abuse guards (see config.abuse_*), which are very high and can be disabled."""
from __future__ import annotations

import hashlib
import hmac
import time
from contextlib import asynccontextmanager

import anyio
from fastapi import Request

from .core import ApiError, AppState, new_id, now, record_failure
from .media import category_for
from .security import client_ip, device_info, hash_key, key_looks_valid, mask_ip
from .upstream import UpstreamError

INTERNAL_HEADER = "x-nex-playground"


def sign_internal(secret: str, key_id: str, ttl: int = 60) -> str:
    """Token the dashboard playground attaches to its in-process call, so a signed-in user can test with a key WITHOUT the server
    ever holding the plaintext key. Bound to one key id, expires in a minute, only verifiable with a per-process random secret."""
    exp = int(now()) + ttl
    mac = hmac.new(secret.encode(), f"{key_id}:{exp}".encode(), hashlib.sha256).hexdigest()
    return f"{key_id}:{exp}:{mac}"


def _verify_internal(secret: str, value: str) -> str | None:
    try:
        key_id, exp, mac = value.split(":", 2)
        good = hmac.new(secret.encode(), f"{key_id}:{exp}".encode(), hashlib.sha256).hexdigest()
        return key_id if secret and int(exp) >= now() and hmac.compare_digest(mac, good) else None
    except (ValueError, AttributeError):
        return None


def extract_key(headers) -> tuple[str | None, str]:
    """-> (candidate key, scheme) where scheme is 'x-api-key' | 'bearer' | 'none'."""
    v = headers.get("x-api-key")
    if v:
        return v.strip(), "x-api-key"
    a = headers.get("authorization") or ""
    if a[:7].lower() == "bearer " and a[7:].strip():
        return a[7:].strip(), "bearer"
    return None, "none"


class Ctx:
    def __init__(self, state: AppState, request: Request, user: dict, key: dict, via: str):
        self.state, self.request, self.user, self.key, self.via = state, request, user, key, via
        self.units, self.log_id, self.started = 1, None, time.perf_counter()

    def headers(self) -> dict:
        return {}   # no quota or plan headers exist: usage is free and unlimited

    async def log(self, route: str, status: int, category: str | None = None):
        s = self.state
        ip = client_ip(self.request.headers, self.request.client.host if self.request.client else None, s.settings.trusted_proxy_hops)
        dev = device_info(self.request.headers.get("user-agent"))
        doc = {"uid": self.user["uid"], "keyId": self.key["id"], "keyPrefix": self.key["prefix"], "mode": self.key.get("mode", "live"), "route": route,
               "category": category or category_for(route), "method": self.request.method, "status": status, "statusClass": status // 100,
               "durationMs": round((time.perf_counter() - self.started) * 1000, 1), "units": 1, "ts": now(), "requestId": self.request.state.request_id,
               "maskedIp": mask_ip(ip), "deviceCategory": dev["deviceCategory"], "via": self.via, "expireAt": now() + s.settings.log_retention_days * 86400}
        self.log_id = new_id("req")
        try:
            await anyio.to_thread.run_sync(s.store.set, "request_logs", self.log_id, doc)
        except Exception:  # logging must never turn a good response into an error
            pass

    @asynccontextmanager
    async def metered(self, route: str, units: int = 1, category: str | None = None):
        """Wrap the handler body: converts upstream failures into API errors and records ONE request-log row (route, status, duration).
        `units` is accepted for backward compatibility and ignored: nothing is metered or limited."""
        status = 500
        try:
            yield self
            status = 200
        except UpstreamError as e:
            status = e.status
            raise ApiError(e.status, e.code, e.message)
        except ApiError as e:
            status = e.status
            raise
        finally:
            await self.log(route, status, category)


async def api_ctx(request: Request):
    state: AppState = request.app.state.gw
    store, cfg = state.store, state.settings
    if store is None:
        raise ApiError(503, "database_not_configured", "This deployment has no database configured, so the API is unavailable.")
    ip = client_ip(request.headers, request.client.host if request.client else None, cfg.trusted_proxy_hops) or "?"

    async def failed(status, code, msg):
        await anyio.to_thread.run_sync(lambda: record_failure(state, "key", ip, 30))
        return ApiError(status, code, msg)

    via, key = "api", None
    internal = request.headers.get(INTERNAL_HEADER)
    if internal:  # dashboard playground: signed, short-lived, bound to one key id
        kid = _verify_internal(state.internal_secret, internal)
        if kid:
            key = await anyio.to_thread.run_sync(store.get, "api_keys", kid)
            via = "playground"
    if key is None:
        candidate, scheme = extract_key(request.headers)
        if scheme == "none":
            raise await failed(401, "missing_api_key", "Send your key as 'X-API-Key: <key>' or 'Authorization: Bearer <key>'. Query-string keys are not accepted.")
        if not key_looks_valid(candidate):
            raise await failed(401, "invalid_api_key", "The API key is invalid.")
        digest = hash_key(candidate, cfg.key_hash_pepper)

        def lookup():
            rows = store.query("api_keys", [("hash", "==", digest)], limit=1)
            return rows[0] if rows and hmac.compare_digest(rows[0]["hash"], digest) else None

        key = await anyio.to_thread.run_sync(lookup)  # read on every request: revocation takes effect immediately
    if not key or key.get("status") != "active":
        raise await failed(401, "invalid_api_key", "The API key is invalid or revoked.")
    if key.get("expiresAt") and key["expiresAt"] < now():
        raise await failed(401, "api_key_expired", "The API key has expired.")
    user = await anyio.to_thread.run_sync(store.get, "users", key["uid"])
    if not user or user.get("status") != "active":
        raise ApiError(403, "account_inactive", "The owning account is suspended or no longer exists.")
    allowed, retry = state.limiter.hit(f"k:{key['id']}", cfg.abuse_burst_per_key) if state.limiter else (True, 0)
    if not allowed:  # flood protection only; see config.abuse_burst_per_key
        raise ApiError(429, "abuse_protection", "Request burst too high for this key. Slow down briefly and retry.", headers={"Retry-After": str(retry)})
    ctx = Ctx(state, request, user, key, via)
    request.state.ctx = ctx
    if now() - (key.get("lastUsedAt") or 0) > 60:
        try:
            await anyio.to_thread.run_sync(store.update, "api_keys", key["id"], {"lastUsedAt": now()})
        except Exception:
            pass
    yield ctx

"""X-API-Key authentication + shared atomic metering (see meter.py). Nothing security-critical lives in process memory."""
from __future__ import annotations

import hmac
import secrets
import time
from contextlib import asynccontextmanager

import anyio
from fastapi import Header, Request

from .meter import LEASE_PADDING, StoreMeter
from .core import ApiError, AppState, effective_plan, month_reset_ts, new_id, now, record_failure
from .media import category_for
from .security import client_ip, device_info, hash_key, key_looks_valid, mask_ip
from .upstream import UpstreamError


class Ctx:
    def __init__(self, state: AppState, request: Request, user: dict, key: dict, plan: dict, token: str, decision: dict, meter):
        self.state, self.request, self.user, self.key, self.plan, self.token, self.meter = state, request, user, key, plan, token, meter
        self.quota_used, self.rpm_used = decision["units"], decision["minuteCount"]
        self.units, self.refund, self.entered, self.log_id = 1, 0, False, None
        self.started = time.perf_counter()

    def headers(self) -> dict:
        p = self.plan
        return {"X-RateLimit-Limit": str(p["requestsPerMinute"]), "X-RateLimit-Remaining": str(max(0, p["requestsPerMinute"] - self.rpm_used)),
                "X-RateLimit-Reset": str(int(now() // 60 * 60 + 60)), "X-Quota-Limit": str(p["monthlyQuota"]),
                "X-Quota-Remaining": str(max(0, p["monthlyQuota"] - self.quota_used)), "X-Quota-Reset": str(month_reset_ts())}

    def entitled(self, name: str) -> bool:
        """Plan entitlement; keys added after a plan was first stored fall back to the shipped default for that plan id."""
        from .plans import DEFAULTS_BY_ID
        ent = self.plan.get("entitlements") or {}
        if name in ent:
            return bool(ent[name])
        return bool(((DEFAULTS_BY_ID.get(self.plan.get("id")) or {}).get("entitlements") or {}).get(name))

    def max_resolution(self) -> int:
        from .plans import DEFAULTS_BY_ID
        return int(self.plan.get("maxResolution") or (DEFAULTS_BY_ID.get(self.plan.get("id")) or {}).get("maxResolution") or 480)

    async def log(self, route: str, status: int, category: str | None = None):
        s = self.state
        ip = client_ip(self.request.headers, self.request.client.host if self.request.client else None, s.settings.trusted_proxy_hops)
        dev = device_info(self.request.headers.get("user-agent"))
        doc = {"uid": self.user["uid"], "keyId": self.key["id"], "keyPrefix": self.key["prefix"], "mode": self.key.get("mode", "live"), "route": route, "category": category or category_for(route),
               "method": self.request.method, "status": status, "statusClass": status // 100, "durationMs": round((time.perf_counter() - self.started) * 1000, 1),
               "units": self.units, "ts": now(), "requestId": self.request.state.request_id, "maskedIp": mask_ip(ip),
               "deviceCategory": dev["deviceCategory"], "expireAt": now() + s.settings.log_retention_days * 86400}
        self.log_id = new_id("req")
        await anyio.to_thread.run_sync(s.store.set, "request_logs", self.log_id, doc)

    @asynccontextmanager
    async def metered(self, route: str, units: int = 1, category: str | None = None):
        """Wrap the upstream call. Usage policy: an admitted request costs 1 unit; upstream failures (502/504) are refunded;
        /usage costs 0. Requests rejected earlier (401/403/422/429) never consume quota."""
        self.entered, self.units, self.refund = True, units, 1 - units
        status = 500
        try:
            yield self
            status = 200
        except UpstreamError as e:
            status = e.status
            if e.status in (502, 504):
                self.units, self.refund = 0, 1
            raise ApiError(e.status, e.code, e.message)
        except ApiError as e:
            status = e.status
            raise
        finally:
            await self.log(route, status, category)


async def api_ctx(request: Request, x_api_key: str | None = Header(default=None)):
    state: AppState = request.app.state.gw
    store, cfg = state.store, state.settings
    if store is None:
        raise ApiError(503, "database_not_configured", "This deployment has no database configured, so the API is unavailable.")
    ip = client_ip(request.headers, request.client.host if request.client else None, cfg.trusted_proxy_hops) or "?"

    async def failed(status, code, msg):
        await anyio.to_thread.run_sync(lambda: record_failure(state, "key", ip, 30))
        return ApiError(status, code, msg)

    if "x-api-key" not in request.headers:
        raise await failed(401, "missing_api_key", "Send your key in the X-API-Key header. Query-string keys are not accepted.")
    if not key_looks_valid(x_api_key or ""):
        raise await failed(401, "invalid_api_key", "The API key is invalid.")
    digest = hash_key(x_api_key, cfg.key_hash_pepper)

    def lookup():
        rows = store.query("api_keys", [("hash", "==", digest)], limit=1)
        return rows[0] if rows and hmac.compare_digest(rows[0]["hash"], digest) else None

    key = await anyio.to_thread.run_sync(lookup)  # read on every request: revocation takes effect immediately (no caching)
    if not key or key.get("status") != "active":
        raise await failed(401, "invalid_api_key", "The API key is invalid or revoked.")
    if key.get("expiresAt") and key["expiresAt"] < now():
        raise await failed(401, "api_key_expired", "The API key has expired.")
    user = await anyio.to_thread.run_sync(store.get, "users", key["uid"])
    if not user or user.get("status") != "active":
        raise ApiError(403, "account_inactive", "The owning account is not active.")
    plan = await anyio.to_thread.run_sync(effective_plan, store, user)

    token, lease = secrets.token_hex(8), cfg.upstream_timeout + LEASE_PADDING
    mtr = state.meter
    try:
        try:
            d = await anyio.to_thread.run_sync(mtr.admit, user["uid"], plan, token, now(), lease)
        except Exception:
            if mtr.name != "redis":
                raise
            mtr = StoreMeter(store)  # optional Redis failed: fall back to the database meter
            d = await anyio.to_thread.run_sync(mtr.admit, user["uid"], plan, token, now(), lease)
    except Exception:  # fail CLOSED: never serve unmetered traffic when the shared counter is unavailable
        raise ApiError(503, "metering_unavailable", "Usage metering is temporarily unavailable. Retry shortly.", headers={"Retry-After": "2"})
    if not d["ok"]:
        h = {"X-RateLimit-Limit": str(plan["requestsPerMinute"]), "X-Quota-Limit": str(plan["monthlyQuota"])}
        if d["retryAfter"] is None:
            h["Retry-After"] = str(max(1, month_reset_ts() - int(now())))
        else:
            h["Retry-After"] = str(d["retryAfter"])
        h["X-Quota-Remaining"] = str(max(0, plan["monthlyQuota"] - d["units"]))
        messages = {"rate_limited": "Per-minute request limit reached for this account.",
                    "concurrency_limited": "Too many concurrent requests for this account.",
                    "quota_exceeded": "Monthly quota exhausted for this account (shared by all keys)."}
        raise ApiError(429, d["code"], messages[d["code"]], headers=h)

    ctx = Ctx(state, request, user, key, plan, token, d, mtr)
    request.state.ctx = ctx
    try:
        if now() - (key.get("lastUsedAt") or 0) > 60:
            await anyio.to_thread.run_sync(store.update, "api_keys", key["id"], {"lastUsedAt": now()})
        yield ctx
    finally:  # always free the concurrency slot; refund if the request never reached the handler (e.g. 422) or upstream failed
        refund = ctx.refund if ctx.entered else 1
        try:
            await anyio.to_thread.run_sync(mtr.release, user["uid"], token, refund, now())
        except Exception:
            pass  # lease expires by itself (upstream_timeout + padding); never mask the response

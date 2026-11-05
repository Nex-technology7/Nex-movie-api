"""OPTIONAL media proxy (disabled by default; needs the admin feature switch AND the plan entitlement `proxy`).
Prefer the direct provider URL or `mode=redirect`: they cost this server no bandwidth. The proxy exists for clients that cannot reach the
provider CDN directly. It never fetches a user-supplied URL (only URLs the provider returned in the same request), forwards a single
validated Range, caps bytes per request / per day / concurrent streams per account, and never follows redirects to unsafe hosts."""
from __future__ import annotations

import secrets
import time

import httpx

from .core import ApiError
from .media import MIME, clean_range, is_safe_media_url

LEASE = 6 * 3600
CHUNK = 64 * 1024
FLUSH = 8 * 1024 * 1024


def feature_enabled(store, name: str = "media_proxy") -> bool:
    return bool(((store.get("settings", f"feature_{name}") if store else None) or {}).get("enabled") is True)


def day_key(uid: str, ts: float | None = None) -> str:
    return f"{uid}_{time.strftime('%Y%m%d', time.gmtime(ts or time.time()))}"


def bytes_today(store, uid: str) -> int:
    return int((store.get("proxy_usage", day_key(uid)) or {}).get("bytes", 0))


def acquire_slot(store, uid: str, limit: int, now_ts: float | None = None) -> str | None:
    now_ts, token = now_ts or time.time(), secrets.token_hex(8)

    def fn(tx):
        d = tx.get("proxy_slots", uid) or {}
        slots = {t: e for t, e in (d.get("slots") or {}).items() if e > now_ts}
        if len(slots) >= limit:
            return None
        slots[token] = now_ts + LEASE
        tx.set("proxy_slots", uid, {"slots": slots})
        return token
    return store.transact(fn)


def release_slot(store, uid: str, token: str) -> None:
    def fn(tx):
        d = tx.get("proxy_slots", uid) or {}
        (d.get("slots") or {}).pop(token, None)
        tx.set("proxy_slots", uid, d)
    store.transact(fn)


def add_bytes(store, uid: str, n: int, daily_limit: int | None) -> bool:
    """Atomically add served bytes. Returns False when the daily budget is exhausted (caller stops the stream)."""
    if n <= 0:
        return True
    ok, _ = store.incr("proxy_usage", day_key(uid), "bytes", n, daily_limit, {"uid": uid, "expireAt": time.time() + 3 * 86400})
    return ok


async def open_upstream(url: str, range_header: str | None, timeout: float, transport=None, hops: int = 3):
    """Open the provider URL as a stream. Returns (response, client). Raises ApiError for unsafe/expired/unavailable sources."""
    headers = {"User-Agent": "nex-movie-api/2", "Accept": "*/*"}
    rng = clean_range(range_header)
    if rng:
        headers["Range"] = rng
    client = httpx.AsyncClient(timeout=httpx.Timeout(timeout, read=60), follow_redirects=False, transport=transport)
    try:
        for _ in range(hops + 1):
            if not is_safe_media_url(url):
                raise ApiError(502, "unsafe_source", "The provider returned a URL this server refuses to fetch.")
            resp = await client.send(client.build_request("GET", url, headers=headers), stream=True)
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                url = str(httpx.URL(url).join(resp.headers["location"]))
                await resp.aclose()
                continue
            break
        else:
            raise ApiError(502, "too_many_redirects", "The provider redirected too many times.")
        if resp.status_code in (401, 403, 404, 410):
            await resp.aclose()
            raise ApiError(410, "source_expired", "The provider no longer serves this file (the URL expired or was revoked). Request a fresh URL and retry.")
        if resp.status_code == 416:
            await resp.aclose()
            raise ApiError(416, "range_not_satisfiable", "The requested byte range cannot be satisfied.")
        if resp.status_code not in (200, 206):
            await resp.aclose()
            raise ApiError(502, "upstream_unavailable", f"The provider answered HTTP {resp.status_code}.")
        return resp, client
    except ApiError:
        await client.aclose()
        raise
    except httpx.TimeoutException:
        await client.aclose()
        raise ApiError(504, "upstream_timeout", "The provider timed out.")
    except httpx.HTTPError:
        await client.aclose()
        raise ApiError(502, "upstream_unavailable", "The provider could not be reached.")


def response_headers(resp, ext: str | None, filename: str | None, cap_hit_possible: bool) -> dict:
    h = {"Content-Type": resp.headers.get("content-type") or MIME.get(ext or "", "application/octet-stream"), "Cache-Control": "private, no-store",
         "X-Content-Type-Options": "nosniff", "Accept-Ranges": resp.headers.get("accept-ranges", "bytes" if resp.status_code == 206 else "none")}
    if resp.headers.get("content-range"):
        h["Content-Range"] = resp.headers["content-range"]
    if resp.headers.get("content-length") and not cap_hit_possible:
        h["Content-Length"] = resp.headers["content-length"]
    if filename:
        h["Content-Disposition"] = f'attachment; filename="{filename}"'
    return h


async def stream_body(resp, client, store, uid: str, token: str, cap: int, daily_limit: int, on_done):
    """Async generator: relays chunks, meters bytes in batches, stops at the per-request cap or the daily budget, always cleans up."""
    import anyio
    sent = pending = 0
    try:
        async for chunk in resp.aiter_raw(CHUNK):
            if sent + len(chunk) > cap:
                chunk = chunk[: cap - sent]
            sent += len(chunk)
            pending += len(chunk)
            yield chunk
            if pending >= FLUSH:
                allowed = await anyio.to_thread.run_sync(add_bytes, store, uid, pending, daily_limit)
                pending = 0
                if not allowed:
                    break
            if sent >= cap:
                break
    finally:
        try:
            await anyio.to_thread.run_sync(add_bytes, store, uid, pending, None)
            await anyio.to_thread.run_sync(release_slot, store, uid, token)
            await anyio.to_thread.run_sync(on_done, sent)
        finally:
            await resp.aclose()
            await client.aclose()

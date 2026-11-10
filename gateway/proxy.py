"""Media relay (mode=proxy) for clients that cannot reach the provider CDN directly. Available to every account; there is no bandwidth
quota. It never fetches a user-supplied URL (only URLs the provider returned in the same request), forwards one validated Range
(so seeking and resumable downloads work wherever the CDN supports Range), refuses unsafe hosts, streams in 64 KiB chunks (never buffers
a file in memory) and keeps a bounded number of simultaneous relays per key purely to protect the server. Prefer mode=json / redirect:
they cost this server no bandwidth."""
from __future__ import annotations

import secrets
import time

import httpx

from .core import ApiError
from .media import MIME, clean_range, is_safe_media_url

LEASE = 6 * 3600
CHUNK = 64 * 1024
_CLIENTS: dict[int, httpx.AsyncClient] = {}


def shared_client(timeout: float, transport=None) -> httpx.AsyncClient:
    """One pooled client per process (keep-alive connections to the CDN). Tests may inject a transport."""
    key = id(transport) if transport is not None else 0
    c = _CLIENTS.get(key)
    if c is None or c.is_closed:
        c = httpx.AsyncClient(timeout=httpx.Timeout(timeout, read=60), follow_redirects=False, transport=transport,
                              limits=httpx.Limits(max_connections=100, max_keepalive_connections=20, keepalive_expiry=30))
        _CLIENTS[key] = c
    return c


async def close_clients():
    for c in list(_CLIENTS.values()):
        await c.aclose()
    _CLIENTS.clear()


def acquire_slot(store, uid_or_key: str, limit: int, now_ts: float | None = None) -> str | None:
    """Reserve one simultaneous-relay slot (anti-abuse). limit <= 0 means unlimited."""
    now_ts, token = now_ts or time.time(), secrets.token_hex(8)
    if limit <= 0:
        return token

    def fn(tx):
        d = tx.get("proxy_slots", uid_or_key) or {}
        slots = {t: e for t, e in (d.get("slots") or {}).items() if e > now_ts}
        if len(slots) >= limit:
            return None
        slots[token] = now_ts + LEASE
        tx.set("proxy_slots", uid_or_key, {"slots": slots})
        return token
    return store.transact(fn)


def release_slot(store, uid_or_key: str, token: str) -> None:
    def fn(tx):
        d = tx.get("proxy_slots", uid_or_key)
        if d:
            (d.get("slots") or {}).pop(token, None)
            tx.set("proxy_slots", uid_or_key, d)
    store.transact(fn)


async def open_upstream(url: str, range_header: str | None, timeout: float, transport=None, hops: int = 3):
    """Open the provider URL as a stream. Returns the response. Raises ApiError for unsafe/expired/unavailable sources
    (410 `source_expired` is the caller's cue to refresh the provider metadata and retry with a fresh URL)."""
    headers = {"User-Agent": "nex-movie-api/3", "Accept": "*/*"}
    rng = clean_range(range_header)
    if rng:
        headers["Range"] = rng
    client = shared_client(timeout, transport)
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
            raise ApiError(410, "source_expired", "The provider no longer serves this file (the URL expired or was revoked).")
        if resp.status_code == 416:
            await resp.aclose()
            raise ApiError(416, "range_not_satisfiable", "The requested byte range cannot be satisfied.")
        if resp.status_code not in (200, 206):
            await resp.aclose()
            raise ApiError(502, "upstream_unavailable", f"The provider answered HTTP {resp.status_code}.")
        return resp
    except ApiError:
        raise
    except httpx.TimeoutException:
        raise ApiError(504, "upstream_timeout", "The provider timed out.")
    except httpx.HTTPError:
        raise ApiError(502, "upstream_unavailable", "The provider could not be reached.")


def response_headers(resp, ext: str | None, filename: str | None) -> dict:
    """Preserve the headers a player/downloader needs (range, length, type, validators); add a safe download filename."""
    h = {"Content-Type": resp.headers.get("content-type") or MIME.get(ext or "", "application/octet-stream"), "Cache-Control": "private, no-store",
         "X-Content-Type-Options": "nosniff", "Accept-Ranges": resp.headers.get("accept-ranges", "bytes" if resp.status_code == 206 else "none")}
    for src, dst in (("content-range", "Content-Range"), ("content-length", "Content-Length"), ("etag", "ETag"), ("last-modified", "Last-Modified")):
        if resp.headers.get(src):
            h[dst] = resp.headers[src]
    if filename:
        h["Content-Disposition"] = f'attachment; filename="{filename}"'
    return h


async def stream_body(resp, store, uid_or_key: str, token: str, on_done):
    """Async generator: relays chunks, always releases the slot and closes the upstream response, reports bytes sent."""
    import anyio
    sent = 0
    try:
        async for chunk in resp.aiter_raw(CHUNK):
            sent += len(chunk)
            yield chunk
    finally:
        try:
            await anyio.to_thread.run_sync(release_slot, store, uid_or_key, token)
            await anyio.to_thread.run_sync(on_done, sent)
        finally:
            await resp.aclose()

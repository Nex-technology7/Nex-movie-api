"""Movie & series streaming / download / quality API (/api/v1/movie/*, /api/v1/series/*). Every route: API key, plan entitlement and
resolution cap, rate/quota metering, usage category logging. URLs come ONLY from the provider; nothing is fabricated."""
from __future__ import annotations

import anyio
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse, StreamingResponse
from typing import Literal

from . import proxy
from .core import ApiError, ok
from .media import MIME, MediaError, build_options, is_safe_media_url, merge_qualities, public_option, safe_filename, select, stream_candidates, subtitles
from .metering import Ctx, api_ctx

router = APIRouter(prefix="/api/v1", tags=["movies", "series"])
Mode = Literal["json", "redirect", "proxy"]


def _up(request: Request):
    return request.app.state.gw.upstream


def _series_args(kind: str, season, episode):
    if kind == "tv_series":
        if not season or not episode:
            raise ApiError(422, "season_episode_required", "Series requests need season and episode (both >= 1). Use /series/episodes to list them.")
        return int(season), int(episode)
    return 0, 0


async def _fetch(request, ctx: Ctx, kind, subject_id, title, season, episode):
    s = request.app.state.gw.settings
    data = await _up(request).media_options(subject_id, title, kind, season, episode, ttl=s.media_cache_seconds)
    if data["limited"] or not data["hasResource"]:
        # Provider-side restriction (region/licence/limit). We report it; we never try to work around it.
        raise ApiError(403 if data["limited"] else 404, "media_restricted" if data["limited"] else "media_unavailable",
                       "The provider does not currently offer this title for playback or download" + (f" (provider code: {data['limitedCode']})." if data["limitedCode"] else "."))
    return data, build_options(data["downloads"], data["streams"])


@router.get("/movie/search", summary="Search movies")
async def movie_search(request: Request, q: str = Query(..., min_length=1, max_length=120), page: int = Query(1, ge=1, le=100),
                       per_page: int = Query(24, ge=1, le=50), ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/movie/search"):
        d = await _up(request).search(q, "movies", page, per_page)
    return ok(request, d["items"], pagination=d["pager"], headers=ctx.headers())


@router.get("/series/search", summary="Search TV series")
async def series_search(request: Request, q: str = Query(..., min_length=1, max_length=120), page: int = Query(1, ge=1, le=100),
                        per_page: int = Query(24, ge=1, le=50), ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/series/search"):
        d = await _up(request).search(q, "tv_series", page, per_page)
    return ok(request, d["items"], pagination=d["pager"], headers=ctx.headers())


@router.get("/movie/details", summary="Movie details")
async def movie_details(request: Request, detail_path: str = Query(..., max_length=200), subject_id: str = Query(..., max_length=25), ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/movie/details"):
        d = await _up(request).details(detail_path, subject_id, "movies")
    return ok(request, d, headers=ctx.headers())


@router.get("/series/details", summary="TV series details")
async def series_details(request: Request, detail_path: str = Query(..., max_length=200), subject_id: str = Query(..., max_length=25), ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/series/details"):
        d = await _up(request).details(detail_path, subject_id, "tv_series")
    return ok(request, d, headers=ctx.headers())


@router.get("/series/episodes", summary="Seasons and episodes (with the resolutions the provider lists per episode)")
async def series_episodes(request: Request, detail_path: str = Query(..., max_length=200), subject_id: str = Query(..., max_length=25), ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/series/episodes"):
        d = await _up(request).episodes(detail_path, subject_id)
    return ok(request, d, headers=ctx.headers())


async def _qualities(request, ctx, kind, route, subject_id, title, season, episode):
    season, episode = _series_args(kind, season, episode)
    async with ctx.metered(route):
        data, opts = await _fetch(request, ctx, kind, subject_id, title, season, episode)
        cap = ctx.max_resolution()
        out = {"title": data["title"], "type": kind, "season": season or None, "episode": episode or None, "planMaxQuality": f"{cap}p",
               "qualities": merge_qualities(opts, cap), "subtitles": [{"language": c["language"], "name": c["name"]} for c in subtitles(data["captions"])],
               "streamAvailable": data["streamAvailable"], "downloadAvailable": data["downloadAvailable"],
               "providerFields": "Frame rate and audio-track details are not supplied by the provider and are therefore not returned. bitrateKbpsEstimate is size/duration."}
    return ok(request, out, headers=ctx.headers())


@router.get("/movie/qualities", summary="Every quality/format the provider offers for a movie (and which your plan allows)")
async def movie_qualities(request: Request, subject_id: str = Query(..., max_length=25), title: str = Query(..., min_length=1, max_length=120), ctx: Ctx = Depends(api_ctx)):
    return await _qualities(request, ctx, "movies", "/api/v1/movie/qualities", subject_id, title, None, None)


@router.get("/series/qualities", summary="Every quality/format the provider offers for one episode")
async def series_qualities(request: Request, subject_id: str = Query(..., max_length=25), title: str = Query(..., min_length=1, max_length=120),
                           season: int = Query(None, ge=1, le=100), episode: int = Query(None, ge=1, le=2000), ctx: Ctx = Depends(api_ctx)):
    return await _qualities(request, ctx, "tv_series", "/api/v1/series/qualities", subject_id, title, season, episode)


async def _deliver(request, ctx: Ctx, kind, purpose, route, subject_id, title, season, episode, quality, mode, filename_override):
    if not ctx.entitled(purpose):  # rejected before metering: costs nothing
        raise ApiError(403, "plan_restricted", f"The {ctx.plan['name']} plan does not include {purpose}. Upgrade to enable it.")
    season, episode = _series_args(kind, season, episode)
    if mode == "proxy" and not ctx.entitled("proxy"):
        raise ApiError(403, "plan_restricted", f"The {ctx.plan['name']} plan does not include proxy delivery. Use mode=json or mode=redirect.")
    s = request.app.state.gw.settings
    async with ctx.metered(route, category=purpose):
        data, opts = await _fetch(request, ctx, kind, subject_id, title, season, episode)
        pool = stream_candidates(opts) if purpose == "stream" else opts["download"]
        if not pool:
            raise ApiError(404, "media_unavailable", f"The provider returned no {'playable' if purpose == 'stream' else 'downloadable'} files for this title.")
        try:
            chosen, auto = select(pool, quality, ctx.max_resolution())
        except MediaError as e:
            raise ApiError(e.status, e.code, e.message, e.details)
        url, ext = chosen["_url"], chosen.get("format")
        if not is_safe_media_url(url):
            raise ApiError(502, "unsafe_source", "The provider returned a URL this API refuses to hand out.")
        fname = (filename_override and safe_filename(filename_override, None, 0, 0, chosen["resolution"], ext)) or safe_filename(data["title"], data["year"], season, episode, chosen["resolution"], ext)
        if mode == "redirect":
            r = RedirectResponse(url, status_code=302)
            r.headers.update({"Cache-Control": "private, no-store", "X-Quality": chosen["quality"], **ctx.headers()})
            return r
        if mode == "proxy":
            return await _proxy(request, ctx, url, ext, fname if purpose == "download" else None)
        body = {**public_option(chosen), "title": data["title"], "year": data["year"], "type": kind, "season": season or None, "episode": episode or None,
                "mime": MIME.get(ext or ""), "url": url, "delivery": "direct", "autoSelected": auto, "requestedQuality": quality or "best",
                "subtitles": subtitles(data["captions"]),
                "availableQualities": [{"quality": o["quality"], "format": o.get("format"), "size": o.get("size")} for o in pool],
                "usage": "Open the url directly (HTML5 <video src>, mobile players, curl -L -C -). The provider honours HTTP Range when it supports it; this API does not touch the bytes in this mode."}
        if purpose == "download":
            body["fileName"] = fname
        else:
            body["adaptive"] = {k: v for k, v in data["adaptive"].items() if v}
            body["source"] = chosen["source"]
        if "expiresAt" not in body:
            body["expiresAt"] = None
            body["expiryNote"] = "The provider did not state an expiry. URLs are short-lived; request a fresh one if playback or download returns 403/410."
    return ok(request, body, headers=ctx.headers())


async def _proxy(request, ctx: Ctx, url, ext, filename):
    gw, s = request.app.state.gw, request.app.state.gw.settings
    store, uid = gw.store, ctx.user["uid"]
    if not proxy.feature_enabled(store):
        raise ApiError(403, "proxy_disabled", "Proxy delivery is disabled on this deployment. Use mode=json (direct URL) or mode=redirect.")
    used = await anyio.to_thread.run_sync(proxy.bytes_today, store, uid)
    if used >= s.proxy_daily_bytes_per_account:
        raise ApiError(429, "proxy_quota_exceeded", "Daily proxy bandwidth for this account is used up. Use mode=json or mode=redirect, or retry tomorrow (UTC).", headers={"Retry-After": "3600"})
    token = await anyio.to_thread.run_sync(proxy.acquire_slot, store, uid, s.proxy_concurrent_per_account)
    if token is None:
        raise ApiError(429, "proxy_concurrency_limited", "Too many simultaneous proxied streams for this account.", headers={"Retry-After": "5"})
    try:
        resp, client = await proxy.open_upstream(url, request.headers.get("range"), s.upstream_timeout, transport=getattr(gw, "proxy_transport", None))
        length = int(resp.headers.get("content-length") or 0)
        cap = min(s.proxy_max_bytes_per_request, s.proxy_daily_bytes_per_account - used)
        if length and length > s.proxy_max_bytes_per_request:
            await resp.aclose(); await client.aclose()
            raise ApiError(413, "too_large_for_proxy", "This file exceeds the per-request proxy limit. Use mode=json (direct URL) or send a Range request.")
    except ApiError:
        await anyio.to_thread.run_sync(proxy.release_slot, store, uid, token)
        raise
    log_id = ctx.log_id

    def done(sent):
        if log_id:
            store.update("request_logs", log_id, {"bytes": sent})

    headers = proxy.response_headers(resp, ext, filename, cap_hit_possible=bool(length and length > cap))
    return StreamingResponse(proxy.stream_body(resp, client, store, uid, token, cap, s.proxy_daily_bytes_per_account, done), status_code=resp.status_code, headers=headers)


def _mk(kind, purpose):
    route = f"/api/v1/{'movie' if kind == 'movies' else 'series'}/{purpose}"
    summary = f"{purpose.title()} a {'movie' if kind == 'movies' else 'series episode'} (quality selectable; mode=json|redirect|proxy)"
    if kind == "movies":
        async def h(request: Request, subject_id: str = Query(..., max_length=25), title: str = Query(..., min_length=1, max_length=120),
                    quality: str = Query("best", max_length=12), mode: Mode = "json", filename: str | None = Query(None, max_length=80), ctx: Ctx = Depends(api_ctx)):
            return await _deliver(request, ctx, kind, purpose, route, subject_id, title, None, None, quality, mode, filename)
    else:
        async def h(request: Request, subject_id: str = Query(..., max_length=25), title: str = Query(..., min_length=1, max_length=120),
                    season: int = Query(None, ge=1, le=100), episode: int = Query(None, ge=1, le=2000), quality: str = Query("best", max_length=12), mode: Mode = "json",
                    filename: str | None = Query(None, max_length=80), ctx: Ctx = Depends(api_ctx)):
            return await _deliver(request, ctx, kind, purpose, route, subject_id, title, season, episode, quality, mode, filename)
    h.__name__ = f"{'movie' if kind == 'movies' else 'series'}_{purpose}"
    router.add_api_route(route.replace("/api/v1", ""), h, methods=["GET"], summary=summary)


for _k in ("movies", "tv_series"):
    for _p in ("stream", "download"):
        _mk(_k, _p)

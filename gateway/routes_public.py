"""Public versioned API (/api/v1), discovery + search + details + account helpers. Auth: X-API-Key or Bearer (see access.py)."""
from __future__ import annotations

from typing import Literal

import anyio
from fastapi import APIRouter, Depends, Query, Request

from .access import Ctx, api_ctx
from .core import now, ok
from .media import MediaError  # noqa: F401  (re-export for tests)

router = APIRouter(prefix="/api/v1", tags=["v1"])
Kind = Literal["movies", "tv_series"]


def _up(request: Request):
    return request.app.state.gw.upstream


@router.get("/search", summary="Search movies, TV series or music")
async def search(request: Request, q: str = Query(..., min_length=1, max_length=120), type: Literal["all", "movies", "tv_series", "music"] = "all",
                 page: int = Query(1, ge=1, le=100), per_page: int = Query(24, ge=1, le=50), ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/search"):
        data = await _up(request).search(q, type, page, per_page)
    return ok(request, data["items"], pagination=data["pager"], headers=ctx.headers())


@router.get("/trending", summary="Trending titles")
async def trending(request: Request, page: int = Query(0, ge=0, le=100), per_page: int = Query(18, ge=1, le=50), ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/trending"):
        data = await _up(request).trending(page, per_page)
    return ok(request, data["items"], pagination=data["pager"], headers=ctx.headers())


@router.get("/homepage", summary="Homepage content listings")
async def homepage(request: Request, ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/homepage"):
        data = await _up(request).homepage()
    return ok(request, data, headers=ctx.headers())


@router.get("/hot", summary="Hot movies and TV series")
async def hot(request: Request, ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/hot"):
        data = await _up(request).hot()
    return ok(request, data, headers=ctx.headers())


@router.get("/popular-searches", summary="What people are searching for")
async def popular(request: Request, ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/popular-searches"):
        data = await _up(request).popular_searches()
    return ok(request, data, headers=ctx.headers())


@router.get("/suggestions", summary="Title suggestions for a keyword")
async def suggestions(request: Request, q: str = Query(..., min_length=1, max_length=120), limit: int = Query(10, ge=1, le=25), ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/suggestions"):
        data = await _up(request).suggestions(q, limit)
    return ok(request, data, headers=ctx.headers())


@router.get("/recommendations", summary="Titles recommended alongside a title")
async def recommendations(request: Request, subject_id: str = Query(..., max_length=25), page: int = Query(1, ge=1, le=100), per_page: int = Query(24, ge=1, le=50),
                          ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/recommendations"):
        data = await _up(request).recommendations(subject_id, page, per_page)
    return ok(request, data["items"], pagination=data["pager"], headers=ctx.headers())


@router.get("/titles/details", summary="Details for one title")
async def details(request: Request, detail_path: str = Query(..., max_length=200), subject_id: str = Query(..., max_length=25), type: Kind = "movies",
                  ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/titles/details"):
        data = await _up(request).details(detail_path, subject_id, type)
    return ok(request, data, headers=ctx.headers())


@router.get("/titles/files", summary="Raw provider file metadata (backward compatible; prefer /qualities)")
async def files(request: Request, subject_id: str = Query(..., max_length=25), title: str | None = Query(None, min_length=1, max_length=120),
                detail_path: str | None = Query(None, max_length=200), type: Kind = "movies", season: int = Query(0, ge=0, le=100), episode: int = Query(0, ge=0, le=2000),
                ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/titles/files"):
        data = await _up(request).files(subject_id, title, type, season, episode, detail_path)
    return ok(request, data, headers=ctx.headers())


@router.get("/providers/mirrors", summary="Reachability and latency of the provider's mirror hosts")
async def mirrors(request: Request, ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/providers/mirrors"):
        data = await _up(request).probe_mirrors()
    return ok(request, data, headers=ctx.headers())


@router.get("/usage", summary="Statistics for the calling key (no quota exists)")
async def usage(request: Request, days: int = Query(30, ge=1, le=90), ctx: Ctx = Depends(api_ctx)):
    s = request.app.state.gw
    since = now() - min(days, s.settings.log_retention_days) * 86400
    base = [("keyId", "==", ctx.key["id"]), ("ts", ">=", since)]
    total = await anyio.to_thread.run_sync(s.store.count, "request_logs", base)
    failed = await anyio.to_thread.run_sync(s.store.count, "request_logs", [*base, ("status", ">=", 400)])
    rows = await anyio.to_thread.run_sync(lambda: s.store.query("request_logs", base, order_by="ts", desc=True, limit=500))
    avg = round(sum(r["durationMs"] for r in rows) / len(rows), 1) if rows else None
    async with ctx.metered("/api/v1/usage"):
        data = {"keyId": ctx.key["id"], "keyPrefix": ctx.key["prefix"], "windowDays": days, "requests": total, "successful": total - failed, "failed": failed,
                "avgDurationMs": avg, "unlimited": True, "retentionDays": s.settings.log_retention_days}
    return ok(request, data, headers=ctx.headers())

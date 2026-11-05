"""Public versioned API: /api/v1 (X-API-Key). Every route wraps a verified moviebox_api capability."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request

from .core import ApiError, month_reset_ts, ok
from .metering import Ctx, api_ctx

router = APIRouter(prefix="/api/v1", tags=["v1"])
Kind = Literal["movies", "tv_series"]


def _up(request: Request):
    return request.app.state.gw.upstream


@router.get("/search", summary="Search movies, TV series or music")
async def search(request: Request, q: str = Query(..., min_length=1, max_length=120),
                 type: Literal["all", "movies", "tv_series", "music"] = "all",
                 page: int = Query(1, ge=1, le=100), per_page: int = Query(24, ge=1, le=50), ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/search"):
        data = await _up(request).search(q, type, page, per_page)
    p = data["pager"]
    return ok(request, data["items"], pagination=p, headers=ctx.headers())


@router.get("/trending", summary="Trending titles")
async def trending(request: Request, page: int = Query(0, ge=0, le=100), per_page: int = Query(18, ge=1, le=50), ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/trending"):
        data = await _up(request).trending(page, per_page)
    return ok(request, data["items"], pagination=data["pager"], headers=ctx.headers())


@router.get("/homepage", summary="Landing-page content listings")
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


@router.get("/titles/details", summary="Details for one title")
async def details(request: Request, detail_path: str = Query(..., max_length=200), subject_id: str = Query(..., max_length=25),
                  type: Kind = "movies", ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/titles/details"):
        data = await _up(request).details(detail_path, subject_id, type)
    return ok(request, data, headers=ctx.headers())


@router.get("/titles/files", summary="Source-file METADATA (URLs are temporary upstream links; nothing is downloaded by this API)")
async def files(request: Request, subject_id: str = Query(..., max_length=25), title: str = Query(..., min_length=1, max_length=120),
                type: Kind = "movies", season: int = Query(0, ge=0, le=100), episode: int = Query(0, ge=0, le=1000), ctx: Ctx = Depends(api_ctx)):
    if not ctx.entitled("files"):  # rejected before metering: costs nothing
        raise ApiError(403, "plan_restricted", f"The {ctx.plan['name']} plan does not include file metadata. Upgrade to Starter or above.")
    async with ctx.metered("/api/v1/titles/files"):
        data = await _up(request).files(subject_id, title, type, season, episode)
    return ok(request, data, headers=ctx.headers())


@router.get("/usage", summary="Your account's plan, quota and limits (does not consume quota)")
async def usage(request: Request, ctx: Ctx = Depends(api_ctx)):
    async with ctx.metered("/api/v1/usage", units=0):
        used = max(0, ctx.quota_used - 1)  # this call's own unit is refunded on release
        data = {"plan": ctx.plan["id"], "monthlyQuota": ctx.plan["monthlyQuota"], "used": used,
                "remaining": max(0, ctx.plan["monthlyQuota"] - used), "requestsPerMinute": ctx.plan["requestsPerMinute"],
                "concurrency": ctx.plan["concurrency"], "entitlements": ctx.plan.get("entitlements", {}), "keyMode": ctx.key.get("mode", "live"),
                "resetsAt": month_reset_ts()}
    ctx.quota_used = used
    return ok(request, data, headers=ctx.headers())

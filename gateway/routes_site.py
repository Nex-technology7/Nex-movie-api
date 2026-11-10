"""Public, unauthenticated site endpoints: status, real statistics for the landing page, and the documentation catalogue."""
from __future__ import annotations

import anyio
from fastapi import APIRouter, Request

from . import __version__
from .catalog import CATEGORIES, ENDPOINTS
from .core import now, ok

router = APIRouter(tags=["site"])


@router.get("/api/status", include_in_schema=False)
def status(request: Request):
    gw = request.app.state.gw
    cfg = gw.settings
    db = "connected" if gw.store is not None else ("unreachable" if cfg.database_configured else "not configured")
    return ok(request, {"api": "operational", "database": db, "upstream": gw.upstream.health(), "version": __version__,
                        "features": {"database": gw.store is not None, "githubSignIn": bool(gw.store is not None and cfg.github_configured), "emailSignIn": gw.store is not None},
                        "setup": None if gw.store is not None else "Set DATABASE_URL (PostgreSQL) to enable accounts and API keys."})


@router.get("/api/public/stats", include_in_schema=False)
async def public_stats(request: Request):
    """Real numbers for the landing page, cached for a minute. Without a database only the endpoint count is returned."""
    gw = request.app.state.gw

    def load():
        data = {"endpoints": len(ENDPOINTS), "categories": len(CATEGORIES) - 1, "users": None, "requests": None, "requestsLast24h": None, "retentionDays": gw.settings.log_retention_days}
        if gw.store is not None:
            data.update({"users": gw.store.count("users"), "requests": gw.store.count("request_logs"), "requestsLast24h": gw.store.count("request_logs", [("ts", ">=", now() - 86400)])})
        return data

    async def go():
        return await anyio.to_thread.run_sync(load)
    data = await gw.cache.get_or_load(("public-stats", gw.store is not None), 60, go)
    return ok(request, {**data, "upstream": gw.upstream.health(), "version": __version__}, headers={"Cache-Control": "public, max-age=30"})


@router.get("/api/docs/catalog", include_in_schema=False)
def catalog(request: Request):
    return ok(request, {"baseUrl": request.app.state.gw.settings.public_base_url or str(request.base_url).rstrip("/"), "categories": [{"id": i, "name": n, "description": d} for i, n, d in CATEGORIES],
                        "endpoints": ENDPOINTS, "auth": {"header": "X-API-Key", "bearer": "Authorization: Bearer <key>", "queryStringKeys": False},
                        "envelope": {"success": True, "data": "...", "meta": {"requestId": "..."}}}, headers={"Cache-Control": "public, max-age=60"})

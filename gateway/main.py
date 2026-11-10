"""Nex Movie API: application factory. Starts with ZERO configuration: the website, docs and health checks work with no database and no
GitHub app. Features that lack configuration report 'not configured' instead of failing. Binds 0.0.0.0:$PORT (see Dockerfile).
The platform is free and unlimited: there is no payment, plan, quota or e-mail code in this application."""
from __future__ import annotations

import asyncio
import logging
import secrets
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .cache import SlidingLimiter, TTLCache
from .config import Settings
from .core import ApiError, AppState, err_response, now, ok, system_event
from .github import GitHubClient
from .migrations import run_migrations
from .proxy import close_clients
from .routes_admin import router as admin_router
from .routes_auth import router as auth_router
from .routes_console import router as console_router
from .routes_local_auth import router as local_auth_router
from .routes_media import router as media_router
from .routes_public import router as public_router
from .routes_site import router as site_router
from .store import build_store
from .upstream import Upstream

log = logging.getLogger("gateway")
WEB_DIR = Path(__file__).parent / "web"
CSP = ("default-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data: https://avatars.githubusercontent.com; style-src 'self'; "
       "font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")
_connect_lock, RETRY_SECONDS = threading.Lock(), 10


def build_state(settings: Settings) -> AppState:
    cache = TTLCache(512)
    return AppState(settings=settings, upstream=Upstream(settings.upstream_timeout, cache, settings.catalogue_cache_seconds), github=GitHubClient(settings), cache=cache,
                    limiter=SlidingLimiter(), started_at=now(), internal_secret=secrets.token_hex(32))


def connect_store(state: AppState) -> bool:
    """Best-effort and re-entrant: a failure leaves the app running in degraded mode and is retried later. Never raises."""
    if state.store is not None or not state.settings.database_configured:
        return state.store is not None
    with _connect_lock:
        if state.store is not None:
            return True
        try:
            store = build_store(state.settings)
            if store is not None:
                stats = run_migrations(store)  # idempotent and non-destructive
                state.store, state.db_error = store, None
                system_event(state, "info", "startup", f"Database connected; schema v{stats['to']} (users updated: {stats['usersUpdated']}).")
        except Exception as e:  # never log the URL (it contains credentials)
            state.db_error = type(e).__name__
            log.warning("database connection failed: %s", state.db_error)
        return state.store is not None


async def _maintenance(app: FastAPI):
    """Background cleanup: expired sessions, logs past retention, auth counters, old system events."""
    state: AppState = app.state.gw
    while True:
        try:
            if state.store is not None:
                n = await anyio.to_thread.run_sync(state.store.purge, now())
                if n:
                    log.info("maintenance purged %s expired rows", n)
        except Exception:
            log.warning("maintenance cycle failed", exc_info=False)
        await asyncio.sleep(600)


def create_app(state: AppState | None = None) -> FastAPI:
    settings = state.settings if state else Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if getattr(app.state, "gw", None) is None:
            app.state.gw = build_state(settings)
        await anyio.to_thread.run_sync(connect_store, app.state.gw)
        task = asyncio.create_task(_maintenance(app))
        yield
        task.cancel()
        await close_clients()
        if app.state.gw.store is not None:
            app.state.gw.store.close()

    app = FastAPI(title="Nex Movie API", version=__version__, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.gw = state
    if state:
        state.cache = state.cache or TTLCache(512)
        state.limiter = state.limiter or SlidingLimiter()
        state.started_at = state.started_at or now()
        state.internal_secret = state.internal_secret or secrets.token_hex(32)
        if state.github is None:
            state.github = GitHubClient(settings)
        if state.upstream is None:
            state.upstream = Upstream(settings.upstream_timeout, state.cache, settings.catalogue_cache_seconds)
        if state.store is not None:
            run_migrations(state.store)

    if settings.allowed_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"],
                           allow_headers=["Content-Type", "X-API-Key", "Authorization", "Range", "X-CSRF-Token"],
                           expose_headers=["Content-Length", "Content-Range", "Accept-Ranges", "Content-Disposition", "X-Request-Id", "Retry-After"])

    @app.middleware("http")
    async def base_middleware(request: Request, call_next):
        request.state.request_id = uuid.uuid4().hex[:16]
        gw: AppState | None = getattr(request.app.state, "gw", None)
        if gw is not None and gw.store is None and settings.database_configured and time.time() - getattr(gw, "_last_try", 0) > RETRY_SECONDS:
            gw._last_try = time.time()
            await anyio.to_thread.run_sync(connect_store, gw)  # database came up after boot? start using it
        try:
            if int(request.headers.get("content-length") or 0) > settings.max_body_bytes:
                resp = err_response(request, ApiError(413, "body_too_large", "Request body too large."))
            else:
                resp = await call_next(request)
        except Exception:  # never leak tracebacks
            log.exception("unhandled error request_id=%s path=%s", request.state.request_id, request.url.path)
            resp = err_response(request, ApiError(500, "internal_error", "Internal server error."))
        resp.headers["X-Request-Id"] = request.state.request_id
        resp.headers.update({"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY", "Content-Security-Policy": CSP,
                             "Permissions-Policy": "geolocation=(), camera=(), microphone=()", "Cross-Origin-Opener-Policy": "same-origin"})
        if settings.secure_cookies:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        path = request.url.path
        if path.startswith(("/api/", "/auth/")):
            resp.headers.setdefault("Cache-Control", "no-store")
        elif path.endswith((".js", ".css", ".html")) or path == "/":
            resp.headers.setdefault("Cache-Control", "no-cache")    # always revalidate (ETag) so a redeploy shows immediately
        return resp

    @app.exception_handler(ApiError)
    async def _api_err(request, e):
        return err_response(request, e)

    @app.exception_handler(RequestValidationError)
    async def _val_err(request, e):
        details = [{"loc": [str(x) for x in d["loc"]], "msg": d["msg"]} for d in e.errors()]
        return err_response(request, ApiError(422, "validation_error", "Request validation failed.", details))

    @app.exception_handler(404)
    async def _404(request, e):
        return err_response(request, ApiError(404, "not_found", "Resource not found."))

    @app.get("/health", include_in_schema=False)
    def health():
        """Liveness: always 200 while the process serves requests. Use this for Render's healthCheckPath."""
        return {"status": "ok"}

    @app.get("/ready", include_in_schema=False)
    def ready(request: Request):
        """Readiness: 200 when the service can do what IT IS CONFIGURED to do. 503 only if a database is configured but unreachable."""
        gw = request.app.state.gw
        info = {"database": "connected" if gw.store is not None else ("unreachable" if settings.database_configured else "not configured")}
        if gw.store is not None:
            try:
                gw.store.ping()
            except Exception:
                info["database"] = "unreachable"
        if info["database"] == "unreachable":
            return JSONResponse({"status": "unavailable", **info}, status_code=503)
        return {"status": "ready" if gw.store is not None else "setup-required", **info}

    for r in (site_router, public_router, media_router, auth_router, local_auth_router, console_router, admin_router):
        app.include_router(r)

    def _openapi():
        if not app.openapi_schema:
            full = get_openapi(title="Nex Movie API", version=__version__, routes=app.routes,
                               description="Authenticate with 'X-API-Key: <key>' or 'Authorization: Bearer <key>'. Free and unlimited. Responses use a {success,data,meta} envelope.")
            full["paths"] = {p: v for p, v in full["paths"].items() if p.startswith("/api/v1/")}
            sch = full.setdefault("components", {}).setdefault("securitySchemes", {})
            sch["ApiKey"] = {"type": "apiKey", "in": "header", "name": "X-API-Key"}
            sch["Bearer"] = {"type": "http", "scheme": "bearer"}
            full["security"] = [{"ApiKey": []}, {"Bearer": []}]
            app.openapi_schema = full
        return app.openapi_schema

    app.openapi = _openapi

    @app.get("/openapi.json", include_in_schema=False)
    def openapi_json():
        return JSONResponse(app.openapi())

    if WEB_DIR.exists():
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


def app_factory() -> FastAPI:  # uvicorn gateway.main:app_factory --factory
    return create_app()

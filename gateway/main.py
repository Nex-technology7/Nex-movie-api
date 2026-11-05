"""Nex Movie API: application factory. Starts with ZERO configuration: the website, docs and health checks work with no database,
no GitHub app, and no optional integration. Features that lack configuration report 'not configured' instead of failing.
Binds 0.0.0.0:$PORT (see Dockerfile)."""
from __future__ import annotations

import asyncio
import logging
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
from .config import Settings
from .core import ApiError, AppState, err_response, now, ok
from .github import GitHubClient
from .integrations import IntegrationManager
from .mailer import ResendMailer
from .migrations import run_migrations
from .plans import DEFAULT_PLANS, seed_plans
from .routes_admin import router as admin_router
from .routes_auth import router as auth_router
from .routes_billing import router as billing_router
from .routes_console import router as console_router
from .routes_local_auth import router as local_auth_router
from .routes_media import router as media_router
from .routes_public import router as public_router
from .store import build_store
from .upstream import Upstream

log = logging.getLogger("gateway")
WEB_DIR = Path(__file__).parent / "web"
CSP = ("default-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data: https://avatars.githubusercontent.com; style-src 'self'; "
       "font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")
_connect_lock, RETRY_SECONDS = threading.Lock(), 10


def build_state(settings: Settings) -> AppState:
    st = AppState(settings=settings, upstream=Upstream(settings.upstream_timeout), github=GitHubClient(settings))
    st.integrations = IntegrationManager(settings, lambda: st.store)
    st.mailer = ResendMailer(st.integrations)
    return st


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
                run_migrations(store)  # idempotent: seeds/merges plans without overwriting edits, upgrades user records
                state.store, state.db_error = store, None
        except Exception as e:  # never log the URL (it contains credentials)
            state.db_error = type(e).__name__
            log.warning("database connection failed: %s", state.db_error)
        return state.store is not None


async def _maintenance(app: FastAPI):
    state: AppState = app.state.gw
    first = True
    while True:
        try:
            if state.store is not None:
                await anyio.to_thread.run_sync(state.store.purge, now())
                if first:
                    await anyio.to_thread.run_sync(state.integrations.validate_env_in_background)
                    first = False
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
        if app.state.gw.store is not None:
            app.state.gw.store.close()

    app = FastAPI(title="Nex Movie API", version=__version__, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.gw = state
    if state:
        if state.integrations is None:
            state.integrations = IntegrationManager(settings, lambda: state.store)
        if state.mailer is None:
            state.mailer = ResendMailer(state.integrations)
        if state.github is None:
            state.github = GitHubClient(settings)
        if state.upstream is None:
            state.upstream = Upstream(settings.upstream_timeout)
        if state.store is not None:
            run_migrations(state.store)

    if settings.allowed_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_methods=["GET", "POST", "PUT", "DELETE"],
                           allow_headers=["Content-Type", "X-API-Key", "X-CSRF-Token"],
                           expose_headers=["X-RateLimit-Limit", "X-RateLimit-Remaining", "X-RateLimit-Reset", "X-Quota-Limit", "X-Quota-Remaining", "X-Quota-Reset", "Retry-After"])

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
        if request.url.path.startswith(("/api/", "/auth/")):
            resp.headers.setdefault("Cache-Control", "no-store")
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

    def db_state(gw: AppState) -> str:
        if gw.store is not None:
            return "connected"
        return "unreachable" if settings.database_configured else "not configured"

    @app.get("/health", include_in_schema=False)
    def health():
        """Liveness: always 200 while the process serves requests. Use this for Render's healthCheckPath."""
        return {"status": "ok"}

    @app.get("/ready", include_in_schema=False)
    def ready(request: Request):
        """Readiness: 200 when the service can do what IT IS CONFIGURED to do. 503 only if a database is configured but unreachable."""
        gw = request.app.state.gw
        info = {"database": db_state(gw), "signIn": bool(gw.store is not None and settings.github_configured)}
        if gw.store is not None:
            try:
                gw.store.ping()
            except Exception:
                info["database"] = "unreachable"
        if info["database"] == "unreachable":
            return JSONResponse({"status": "unavailable", **info}, status_code=503)
        return {"status": "ready" if gw.store is not None else "setup-required", **info}

    @app.get("/api/status", include_in_schema=False)
    def status(request: Request):
        gw = request.app.state.gw
        feats = {"database": gw.store is not None, "signIn": bool(gw.store is not None and settings.github_configured), "payments": bool(gw.store is not None and gw.payments_active()),
                 "email": bool(gw.store is not None and gw.integrations.active("email")), "emailAuth": bool(gw.store is not None and gw.mailer.available()), "redis": bool(gw.store is not None and gw.integrations.active("redis"))}
        return ok(request, {"api": "operational", "upstream": gw.upstream.health(), "version": __version__, "features": feats,
                            "setup": None if feats["signIn"] else ("Set DATABASE_URL" if gw.store is None else "Set GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET") + " to enable sign-in."})

    @app.get("/api/plans", include_in_schema=False)
    def plans(request: Request):
        gw = request.app.state.gw
        rows = sorted(gw.store.query("plans", limit=10), key=lambda p: p["order"]) if gw.store is not None else DEFAULT_PLANS  # works with no database
        return ok(request, [p for p in rows if p.get("available", True)])

    app.include_router(public_router)
    app.include_router(media_router)
    app.include_router(auth_router)
    app.include_router(local_auth_router)
    app.include_router(console_router)
    app.include_router(admin_router)
    app.include_router(billing_router)

    def _openapi():
        if not app.openapi_schema:
            full = get_openapi(title="Nex Movie API", version=__version__, routes=app.routes,
                               description="Authenticate with the X-API-Key header. Responses use a {success,data,meta} envelope.")
            full["paths"] = {p: v for p, v in full["paths"].items() if p.startswith("/api/v1/")}
            full.setdefault("components", {}).setdefault("securitySchemes", {})["ApiKey"] = {"type": "apiKey", "in": "header", "name": "X-API-Key"}
            full["security"] = [{"ApiKey": []}]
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

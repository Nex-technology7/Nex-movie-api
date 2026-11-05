"""Cookie-session authentication for the console/admin APIs. Authorization (admin) is ALWAYS derived server-side from the stored user."""
from __future__ import annotations

import hmac
from urllib.parse import urlparse

from fastapi import Request

from .core import ApiError, AppState, now
from .oauth import is_admin
from .sessions import cookie_name, delete_session, load_session

SAFE = {"GET", "HEAD", "OPTIONS"}


class Principal(dict):
    @property
    def uid(self): return self["uid"]
    @property
    def is_admin(self): return bool(self.get("isAdmin"))
    @property
    def csrf(self): return self["csrf"]


def _state(request: Request) -> AppState:
    return request.app.state.gw


def origin_ok(request: Request, settings) -> bool:
    """Defence in depth against cross-site writes: if the browser sent Origin, it must be OUR origin."""
    origin = request.headers.get("origin")
    if not origin:
        return True  # non-browser clients; CSRF header below still required
    if settings.public_base_url:
        return origin.rstrip("/") == settings.public_base_url
    return urlparse(origin).netloc == request.headers.get("host", "")


def require_db(state: AppState):
    if state.store is None:
        raise ApiError(503, "database_not_configured", "This deployment has no database configured yet, so accounts are unavailable. The public site and docs still work.")


def current_user(request: Request) -> Principal:
    state = _state(request)
    require_db(state)
    token = request.cookies.get(cookie_name(state.settings))
    s = load_session(state.store, state.settings, token, now())
    if not s:
        raise ApiError(401, "not_authenticated", "Sign in to continue.")
    user = state.store.get("users", s["uid"])
    if not user or user.get("status") != "active":
        delete_session(state.store, token)
        raise ApiError(403, "account_suspended", "This account is suspended or no longer exists.")
    if request.method not in SAFE:
        if not origin_ok(request, state.settings):
            raise ApiError(403, "csrf_failed", "Cross-origin request blocked.")
        sent = request.headers.get("x-csrf-token", "")
        if not sent or not hmac.compare_digest(sent.encode(), s["csrf"].encode()):
            raise ApiError(403, "csrf_failed", "Missing or invalid CSRF token. Reload the page and try again.")
    p = Principal(uid=user["uid"], email=user.get("email"), name=user.get("displayName"), picture=user.get("photoURL"),
                  isAdmin=is_admin(state.settings, user), csrf=s["csrf"])
    request.state.principal = p
    return p


active_user = current_user


def admin_user(request: Request) -> Principal:
    p = current_user(request)  # re-evaluated from the database on EVERY admin request
    if not p.is_admin:
        raise ApiError(403, "forbidden", "Administrator access required.")
    return p

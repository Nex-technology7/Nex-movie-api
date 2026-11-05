"""GitHub OAuth routes: login, callback, logout, link/unlink."""
from __future__ import annotations

import hashlib
import hmac

import anyio
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from . import oauth
from .auth import Principal, SAFE, current_user, origin_ok
from .core import ApiError, audit, now, ok, security_event
from .security import client_ip, device_info, mask_ip
from .sessions import cookie_name, create_session, delete_session, delete_user_sessions, load_session

router = APIRouter(tags=["auth"])
STATE_COOKIE = "nex_oauth_state"


def S(request: Request):
    return request.app.state.gw


def _ip(request, s):
    return client_ip(request.headers, request.client.host if request.client else None, s.settings.trusted_proxy_hops) or "?"


def _go(path: str) -> RedirectResponse:
    r = RedirectResponse(path, status_code=303)
    r.headers["Cache-Control"] = "no-store"
    return r


def _throttle(s, bucket: str, ip: str, limit: int, window: int = 60) -> bool:
    key = f"{bucket}_{hashlib.sha256(ip.encode()).hexdigest()[:20]}_{int(now() // window)}"
    allowed, _ = s.store.incr("authfail", key, "n", 1, limit, {"expireAt": now() + 3600})
    return allowed


def _start(request: Request, mode: str, uid: str | None, next_: str | None):
    s = S(request)
    if not s.settings.github_configured:
        return _go("/#/signin?error=github_not_configured")
    if s.store is None:
        return _go("/#/signin?error=database_not_configured")
    if not _throttle(s, "oauthstart", _ip(request, s), 20):
        return _go("/#/signin?error=too_many_attempts")
    url, state = oauth.begin(s.store, s.settings, s.github, mode, uid, next_, now())
    r = RedirectResponse(url, status_code=302)
    r.set_cookie(STATE_COOKIE, state, max_age=oauth.STATE_TTL, httponly=True, secure=s.settings.secure_cookies, samesite="lax", path="/auth")
    r.headers["Cache-Control"] = "no-store"
    return r


@router.get("/auth/github/login", include_in_schema=False)
def login(request: Request, next: str | None = None):
    return _start(request, "login", None, next)


@router.get("/auth/github/link", include_in_schema=False)
def link(request: Request, p: Principal = Depends(current_user)):
    return _start(request, "link", p.uid, "/#/settings")


@router.get("/auth/github/callback", include_in_schema=False)
async def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    s = S(request)
    if s.store is None or not s.settings.github_configured:
        return _go("/#/signin?error=github_not_configured")
    ip = _ip(request, s)
    resp = None
    try:
        if error:
            raise oauth.OAuthError("access_denied", "Sign-in was cancelled.")
        dev = device_info(request.headers.get("user-agent"))
        res = await oauth.complete(s.store, s.settings, s.github, code, state, request.cookies.get(STATE_COOKIE), now(), mask_ip(ip), dev)
        resp = _go(res["next"])
        if res["mode"] == "login":
            token, _csrf = await anyio.to_thread.run_sync(create_session, s.store, s.settings, res["uid"], now(), mask_ip(ip), dev["deviceCategory"])
            resp.set_cookie(cookie_name(s.settings), token, max_age=s.settings.session_days * 86400, httponly=True, secure=s.settings.secure_cookies, samesite="lax", path="/")
            await anyio.to_thread.run_sync(security_event, s, res["uid"], "sign_in" if not res["created"] else "sign_up", mask_ip(ip), dev)
        else:
            await anyio.to_thread.run_sync(security_event, s, res["uid"], "account_linked", mask_ip(ip), dev)
    except oauth.OAuthError as e:
        if e.code in ("state_mismatch", "state_invalid", "github_error"):
            await anyio.to_thread.run_sync(_throttle, s, "oauthfail", ip, 15)
        resp = _go(f"/#/signin?error={e.code}")
    resp.delete_cookie(STATE_COOKIE, path="/auth")
    return resp


@router.post("/auth/logout", include_in_schema=False)
def logout(request: Request):
    """Always clears the cookie. If a valid session exists it is deleted (CSRF-checked) so a stolen cookie cannot be replayed."""
    s = S(request)
    name = cookie_name(s.settings)
    token = request.cookies.get(name)
    if s.store is not None and token:
        sess = load_session(s.store, s.settings, token, now())
        if sess:
            sent = request.headers.get("x-csrf-token", "")
            if not origin_ok(request, s.settings) or not sent or not hmac.compare_digest(sent.encode(), sess["csrf"].encode()):
                raise ApiError(403, "csrf_failed", "Missing or invalid CSRF token.")
            delete_session(s.store, token)
    r = ok(request, {"signedOut": True})
    r.delete_cookie(name, path="/")
    return r


@router.post("/auth/logout-all", include_in_schema=False)
def logout_all(request: Request, p: Principal = Depends(current_user)):
    s = S(request)
    n = delete_user_sessions(s.store, p.uid)
    security_event(s, p.uid, "sessions_revoked", mask_ip(_ip(request, s)), device_info(request.headers.get("user-agent")))
    r = ok(request, {"revoked": n})
    r.delete_cookie(cookie_name(s.settings), path="/")
    return r


@router.delete("/api/console/identities/{gid}", include_in_schema=False)
def unlink_identity(gid: str, request: Request, p: Principal = Depends(current_user)):
    s = S(request)
    try:
        oauth.unlink(s.store, p.uid, gid)
    except oauth.OAuthError as e:
        raise ApiError(409 if e.code != "not_found" else 404, e.code, e.message)
    audit(s, p.uid, "identity.unlinked", p.uid, {"githubId": gid})
    return ok(request, {"unlinked": gid})

"""Email/password routes. Unauthenticated writes are protected against cross-site abuse (JSON-only bodies + Origin check) and against
user enumeration (identical responses). All logic lives in localauth.py."""
from __future__ import annotations

import anyio
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from . import localauth as la
from .auth import Principal, current_user, origin_ok
from .core import ApiError, now, ok, security_event
from .routes_auth import _ip
from .security import device_info, mask_ip
from .sessions import cookie_name, create_session

router = APIRouter(tags=["auth"])


class RegisterIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)
    name: str | None = Field(default=None, max_length=60)


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class EmailIn(BaseModel):
    email: str = Field(max_length=254)


class TokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=100)


class ResetIn(TokenIn):
    password: str = Field(max_length=200)


class ChangeIn(BaseModel):
    current: str | None = Field(default=None, max_length=200)
    password: str = Field(max_length=200)


def S(request: Request):
    return request.app.state.gw


def _guard(request: Request):
    s = S(request)
    if s.store is None:
        raise ApiError(503, "database_not_configured", "This deployment has no database configured yet, so accounts are unavailable.")
    if not origin_ok(request, s.settings):
        raise ApiError(403, "csrf_failed", "Cross-origin request blocked.")
    return s


def _run(fn, *a):
    try:
        return fn(*a)
    except la.AuthError as e:
        raise ApiError(e.status, e.code, e.message, e.details, headers={"Retry-After": str(e.retry_after)} if e.retry_after else None)


def _issue(request: Request, s, uid: str, kind: str):
    ip, dev = _ip(request, s), device_info(request.headers.get("user-agent"))
    token, _csrf = create_session(s.store, s.settings, uid, now(), mask_ip(ip), dev["deviceCategory"])
    security_event(s, uid, kind, mask_ip(ip), dev)
    r = ok(request, {"signedIn": True})
    r.set_cookie(cookie_name(s.settings), token, max_age=s.settings.session_days * 86400, httponly=True, secure=s.settings.secure_cookies, samesite="lax", path="/")
    return r


@router.post("/auth/register", status_code=202, include_in_schema=False)
def register(body: RegisterIn, request: Request):
    s = _guard(request)
    return ok(request, _run(la.register, s.store, s.settings, s.mailer, body.email, body.password, body.name, _ip(request, s), now()), status=202)


@router.post("/auth/login", include_in_schema=False)
def login(body: LoginIn, request: Request):
    s = _guard(request)
    uid = _run(la.login, s.store, s.settings, body.email, body.password, _ip(request, s), now())
    return _issue(request, s, uid, "sign_in_password")


@router.post("/auth/verify-email", include_in_schema=False)
def verify_email(body: TokenIn, request: Request):
    s = _guard(request)
    _run(la.verify_email, s.store, body.token, now())
    return ok(request, {"verified": True})


@router.post("/auth/resend-verification", include_in_schema=False)
def resend(body: EmailIn, request: Request):
    s = _guard(request)
    return ok(request, _run(la.resend_verification, s.store, s.settings, s.mailer, body.email, _ip(request, s), now()))


@router.post("/auth/forgot-password", include_in_schema=False)
def forgot(body: EmailIn, request: Request):
    s = _guard(request)
    return ok(request, _run(la.forgot_password, s.store, s.settings, s.mailer, body.email, _ip(request, s), now()))


@router.post("/auth/reset-password", include_in_schema=False)
def reset(body: ResetIn, request: Request):
    s = _guard(request)
    _run(la.reset_password, s.store, s.settings, body.token, body.password, now())
    return ok(request, {"reset": True})


@router.post("/api/console/change-password", include_in_schema=False)
def change_password(body: ChangeIn, request: Request, p: Principal = Depends(current_user)):
    s = S(request)
    _run(la.change_password, s.store, s.settings, p.uid, body.current, body.password, now())
    return _issue(request, s, p.uid, "password_changed")   # all old sessions were revoked; this device gets a fresh one

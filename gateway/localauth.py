"""Email + password accounts: registration (no mail service needed), login, password change. Framework-independent.

Security properties: scrypt hashes; constant-work login whether or not the account exists; per-IP and per-email throttling in the shared
database; addresses registered with a password are UNVERIFIED and therefore never grant admin rights; a password change revokes all sessions.
There is no e-mail based password reset because the platform has no mail dependency: sign in with GitHub, or ask an administrator."""
from __future__ import annotations

import hashlib
import secrets

from . import passwords as pw
from .sessions import delete_user_sessions


class AuthError(Exception):
    def __init__(self, status: int, code: str, message: str, details=None, retry_after: int | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details, self.retry_after = status, code, message, details, retry_after


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def throttle(store, bucket: str, ident: str, limit: int, window: int, now_ts: float):
    key = f"{bucket}_{_h(ident)[:20]}_{int(now_ts // window)}"
    ok, _ = store.incr("authfail", key, "n", 1, limit, {"expireAt": now_ts + window * 2})
    if not ok:
        raise AuthError(429, "too_many_attempts", "Too many attempts. Please wait and try again.", retry_after=window)


def register(store, settings, email: str, password: str, name: str | None, ip: str, now_ts: float) -> str:
    """Create an account that can sign in immediately: no e-mail service is required. The address is stored UNVERIFIED (emailVerified=False),
    so it can never grant admin rights and is discarded if the real owner later signs in with a GitHub-verified address (pre-hijacking defence).
    Returns the new uid. Raises 409 if a verified account already uses the address."""
    throttle(store, "reg_ip", ip, 10, 3600, now_ts)
    try:
        e = pw.normalize_email(email)
    except ValueError as ex:
        raise AuthError(422, "invalid_email", str(ex))
    errs = pw.policy_errors(password, e, settings.password_min_length)
    if errs:
        raise AuthError(422, "weak_password", "Choose a stronger password.", errs)
    throttle(store, "reg_mail", e, 5, 3600, now_ts)
    phash = pw.hash_password(password)           # slow: done before taking any lock
    uid = "usr_" + secrets.token_hex(8)

    def fn(tx):
        holder = tx.get("emails", e)
        hu = tx.get("users", holder["uid"]) if holder else None
        if hu:
            return "exists"                       # verified OR unverified: an existing account is never replaced by a newcomer
        tx.set("users", uid, {"uid": uid, "email": e, "emailLower": e, "emailVerified": False, "passwordHash": phash, "displayName": (name or e.split("@")[0])[:60],
                              "status": "active", "createdAt": now_ts, "identities": []})
        tx.set("emails", e, {"uid": uid})
        return "created"

    if store.transact(fn) == "exists":
        raise AuthError(409, "email_in_use", "An account with this email already exists. Sign in instead.")
    return uid


def login(store, settings, email: str, password: str, ip: str, now_ts: float) -> str:
    try:
        e = pw.normalize_email(email)
    except ValueError:
        pw.verify_password(password, None)
        raise AuthError(401, "invalid_credentials", "Incorrect email or password.")
    throttle(store, "login_ip", ip, 30, 900, now_ts)
    throttle(store, "login_mail", e, 10, 900, now_ts)
    h = store.get("emails", e)
    u = store.get("users", h["uid"]) if h else None
    ok = pw.verify_password(password, (u or {}).get("passwordHash"))    # same work whether or not the account exists
    if not u or not ok:
        raise AuthError(401, "invalid_credentials", "Incorrect email or password.")
    if u.get("status") != "active":
        raise AuthError(403, "account_suspended", "This account is suspended.")
    store.update("users", u["uid"], {"lastLoginAt": now_ts})
    return u["uid"]


def change_password(store, settings, uid: str, current: str | None, new_password: str, now_ts: float) -> None:
    """Caller must already be authenticated. Accounts without a password (GitHub-only) may set one without a current password.
    ALL existing sessions are revoked; the route then issues a fresh session for the current device."""
    u = store.get("users", uid)
    if not u:
        raise AuthError(404, "not_found", "User not found.")
    throttle(store, "chgpw", uid, 10, 900, now_ts)
    if u.get("passwordHash") and not pw.verify_password(current or "", u["passwordHash"]):
        raise AuthError(403, "invalid_credentials", "The current password is incorrect.")
    errs = pw.policy_errors(new_password, u.get("email") or "", settings.password_min_length)
    if errs:
        raise AuthError(422, "weak_password", "Choose a stronger password.", errs)
    store.update("users", uid, {"passwordHash": pw.hash_password(new_password), "passwordChangedAt": now_ts})
    delete_user_sessions(store, uid)

"""Email + password accounts: registration with email verification, login, password reset/change. Framework-independent.

Security properties: scrypt hashes; single-use hashed tokens (24 h verify / 1 h reset); responses never reveal whether an email is
registered; login blocked until the email is verified; per-IP and per-email throttling in the shared database; an unverified
registration can never hold an email address against its real owner (pre-hijacking defence); password reset revokes all sessions."""
from __future__ import annotations

import hashlib
import secrets

from . import passwords as pw
from .sessions import delete_user_sessions

VERIFY_TTL, RESET_TTL = 24 * 3600, 3600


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


def _token(store, uid: str, kind: str, ttl: int, now_ts: float, extra: dict | None = None) -> str:
    t = secrets.token_urlsafe(32)
    store.set("auth_tokens", _h(t), {"uid": uid, "kind": kind, "createdAt": now_ts, "expireAt": now_ts + ttl, **(extra or {})})
    return t


def _consume(store, token: str, kind: str, now_ts: float) -> dict:
    sid = _h(token or "")

    def fn(tx):
        d = tx.get("auth_tokens", sid)
        if d:
            tx.delete("auth_tokens", sid)   # single use
        return d
    d = store.transact(fn)
    if not d or d["kind"] != kind or d["expireAt"] < now_ts:
        raise AuthError(400, "invalid_or_expired_token", "This link is invalid or has expired. Request a new one.")
    return d


def _mail(mailer, to: str, subject: str, text: str):
    if not mailer or not mailer.send(to, subject, text):
        raise AuthError(503, "email_unavailable", "The verification email could not be sent right now. Please try again later.")


def email_auth_available(mailer) -> bool:
    return bool(mailer and mailer.available())


def register(store, settings, mailer, email: str, password: str, name: str | None, ip: str, now_ts: float) -> dict:
    if not email_auth_available(mailer):
        raise AuthError(503, "email_signup_unavailable", "Email sign-up is unavailable because outgoing email is not enabled on this deployment. Use GitHub sign-in.")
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
        if hu and hu.get("emailVerified") is True:
            return "exists"                       # never reveal this to the caller
        if hu:                                    # unverified squatter: the new registration replaces it
            tx.delete("users", hu["uid"])
        tx.set("users", uid, {"uid": uid, "email": e, "emailLower": e, "emailVerified": False, "passwordHash": phash, "displayName": (name or e.split("@")[0])[:60],
                              "planId": "free", "planSource": "default", "status": "active", "createdAt": now_ts, "identities": []})
        tx.set("emails", e, {"uid": uid})
        return "created"

    outcome = store.transact(fn)
    if outcome == "created":
        t = _token(store, uid, "verify", VERIFY_TTL, now_ts)
        try:
            _mail(mailer, e, "Verify your Nex Movie API email", f"Welcome to Nex Movie API.\n\nConfirm your email address (valid 24 hours):\n{settings.public_base_url}/#/verify-email/{t}\n\nIf you did not sign up, ignore this message.")
        except AuthError:
            store.delete("users", uid); store.delete("emails", e)   # do not leave an account the owner can never verify
            raise
    return {"status": "verification_sent"}      # identical for new and existing addresses


def verify_email(store, token: str, now_ts: float) -> str:
    d = _consume(store, token, "verify", now_ts)

    def fn(tx):
        u = tx.get("users", d["uid"])
        if not u:
            return None
        u["emailVerified"] = True
        tx.set("users", u["uid"], u)
        return u["uid"]
    uid = store.transact(fn)
    if not uid:
        raise AuthError(400, "invalid_or_expired_token", "This link is invalid or has expired. Request a new one.")
    return uid


def resend_verification(store, settings, mailer, email: str, ip: str, now_ts: float) -> dict:
    throttle(store, "resend_ip", ip, 10, 3600, now_ts)
    try:
        e = pw.normalize_email(email)
    except ValueError:
        return {"status": "ok"}
    throttle(store, "resend_mail", e, 3, 3600, now_ts)
    h = store.get("emails", e)
    u = store.get("users", h["uid"]) if h else None
    if u and u.get("emailVerified") is not True and u.get("passwordHash") and email_auth_available(mailer):
        t = _token(store, u["uid"], "verify", VERIFY_TTL, now_ts)
        mailer.send(e, "Verify your Nex Movie API email", f"Confirm your email address (valid 24 hours):\n{settings.public_base_url}/#/verify-email/{t}")
    return {"status": "ok"}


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
    if u.get("emailVerified") is not True:
        raise AuthError(403, "email_not_verified", "Verify your email address first. Check your inbox or request a new link.")
    store.update("users", u["uid"], {"lastLoginAt": now_ts})
    return u["uid"]


def forgot_password(store, settings, mailer, email: str, ip: str, now_ts: float) -> dict:
    throttle(store, "forgot_ip", ip, 10, 3600, now_ts)
    try:
        e = pw.normalize_email(email)
    except ValueError:
        return {"status": "ok"}
    throttle(store, "forgot_mail", e, 3, 3600, now_ts)
    h = store.get("emails", e)
    u = store.get("users", h["uid"]) if h else None
    if u and u.get("emailVerified") is True and u.get("status") == "active" and email_auth_available(mailer):
        nonce = secrets.token_hex(8)
        store.update("users", u["uid"], {"resetNonce": nonce})          # invalidates any earlier reset link
        t = _token(store, u["uid"], "reset", RESET_TTL, now_ts, {"nonce": nonce})
        mailer.send(e, "Reset your Nex Movie API password", f"Choose a new password (link valid 1 hour):\n{settings.public_base_url}/#/reset-password/{t}\n\nIf you did not ask for this, ignore it; your password is unchanged.")
    return {"status": "ok"}                                            # same answer whether or not the account exists


def reset_password(store, settings, token: str, new_password: str, now_ts: float) -> str:
    d = _consume(store, token, "reset", now_ts)
    u = store.get("users", d["uid"])
    if not u or u.get("resetNonce") != d.get("nonce"):
        raise AuthError(400, "invalid_or_expired_token", "This link is invalid or has expired. Request a new one.")
    errs = pw.policy_errors(new_password, u.get("email") or "", settings.password_min_length)
    if errs:
        raise AuthError(422, "weak_password", "Choose a stronger password.", errs)
    phash = pw.hash_password(new_password)
    store.update("users", u["uid"], {"passwordHash": phash, "emailVerified": True, "resetNonce": None, "passwordChangedAt": now_ts})   # mailbox control proven
    delete_user_sessions(store, u["uid"])                              # every existing session dies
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

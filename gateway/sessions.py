"""Server-side sessions. The browser holds only a random 256-bit token (HttpOnly cookie); the server stores its SHA-256.
Absolute lifetime + idle timeout, rotation on login, per-session CSRF token, bulk revocation. No JWTs, no client-side state."""
from __future__ import annotations

import hashlib
import secrets

PLAIN, HOST = "nex_session", "__Host-nex_session"
TOUCH_EVERY = 300  # seconds between lastSeen writes


def cookie_name(settings) -> str:
    return HOST if settings.secure_cookies else PLAIN  # __Host- prefix: Secure, Path=/, no Domain, cannot be set by subdomains


def _id(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(store, settings, uid: str, now_ts: float, masked_ip: str = "", device: str = "") -> tuple[str, str]:
    """Always mints a NEW token (session fixation impossible). Returns (cookie token, csrf token)."""
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    exp = now_ts + settings.session_days * 86400
    store.set("sessions", _id(token), {"uid": uid, "csrf": csrf, "createdAt": now_ts, "lastSeen": now_ts, "expiresAt": exp, "expireAt": exp,
                                       "maskedIp": masked_ip, "device": device})
    return token, csrf


def load_session(store, settings, token: str | None, now_ts: float) -> dict | None:
    if not token or len(token) > 100:
        return None
    sid = _id(token)
    s = store.get("sessions", sid)
    if not s:
        return None
    if s["expiresAt"] < now_ts or s["lastSeen"] < now_ts - settings.session_idle_hours * 3600:
        store.delete("sessions", sid)
        return None
    if now_ts - s["lastSeen"] > TOUCH_EVERY:
        store.update("sessions", sid, {"lastSeen": now_ts})
    return s


def delete_session(store, token: str | None) -> None:
    if token:
        store.delete("sessions", _id(token))


def delete_user_sessions(store, uid: str) -> int:
    return store.delete_where("sessions", [("uid", "==", uid)])

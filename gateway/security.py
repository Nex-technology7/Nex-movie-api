"""Key generation/hashing, IP masking, approximate device detection."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
import secrets

KEY_PREFIX = "nma_"
KEY_MODES = ("live", "test")
MAC_NOTICE = "Unavailable — browsers and internet routing do not expose device MAC addresses to this server."


def generate_api_key(mode: str = "live", pepper: str = "") -> tuple[str, str, str]:
    """Return (plaintext, hash, display prefix). Plaintext is shown once, never stored.
    Format: nma_live_<secret> or nma_test_<secret>; the secret is 256 bits from `secrets` (URL-safe, no spaces)."""
    if mode not in KEY_MODES:
        raise ValueError("mode must be live or test")
    secret = secrets.token_urlsafe(32)
    head = f"{KEY_PREFIX}{mode}_"
    plaintext = head + secret
    return plaintext, hash_key(plaintext, pepper), plaintext[: len(head) + 6]


def hash_key(plaintext: str, pepper: str = "") -> str:
    """HMAC-SHA256 with a server-side pepper when KEY_HASH_PEPPER is set, plain SHA-256 otherwise. Keys are random 256-bit
    values, so a fast hash is appropriate (no password-style stretching). Changing the pepper invalidates all keys."""
    if pepper:
        return hmac.new(pepper.encode(), plaintext.encode(), hashlib.sha256).hexdigest()
    return hashlib.sha256(plaintext.encode()).hexdigest()


def key_looks_valid(value: str) -> bool:
    return bool(re.fullmatch(re.escape(KEY_PREFIX) + r"(live|test)_[A-Za-z0-9_\-]{40,64}", value or ""))


def key_mode(value: str) -> str:
    return "test" if (value or "").startswith(KEY_PREFIX + "test_") else "live"


def constant_time_eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def mask_ip(ip: str | None) -> str:
    if not ip:
        return "unknown"
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        return "unknown"
    if addr.version == 4:
        a, b, c, _ = str(addr).split(".")
        return f"{a}.{b}.{c}.xxx"
    groups = addr.exploded.split(":")
    return ":".join(groups[:3]) + ":xxxx:xxxx:xxxx:xxxx:xxxx"


def client_ip(headers, peer: str | None, hops: int = 1) -> str | None:
    """Spoof-resistant client IP. Each trusted proxy APPENDS the address it saw to X-Forwarded-For, so the entry that
    the outermost trusted proxy appended is `parts[-hops]`. Anything to its left is attacker-controlled and ignored.
    hops=0 means no trusted proxy: use the socket peer only."""
    xff = headers.get("x-forwarded-for")
    if xff and hops >= 1:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if len(parts) >= hops:
            return parts[-hops]
    return peer


def device_info(user_agent: str | None) -> dict:
    """Approximate and spoofable. Category + coarse browser family only; the raw UA string is not stored."""
    ua = (user_agent or "").lower()
    if not ua:
        category = "unknown"
    elif "ipad" in ua or "tablet" in ua or ("android" in ua and "mobile" not in ua):
        category = "tablet"
    elif any(t in ua for t in ("iphone", "ipod", "mobile", "android")):
        category = "mobile"
    elif any(t in ua for t in ("windows", "macintosh", "x11", "linux", "cros")):
        category = "desktop/PC"
    else:
        category = "unknown"
    browser = "other"
    for needle, name in (("edg/", "Edge"), ("opr/", "Opera"), ("firefox", "Firefox"), ("chrome", "Chrome"), ("safari", "Safari"), ("curl", "curl"), ("python", "Python"), ("node", "Node.js")):
        if needle in ua:
            browser = name
            break
    return {"deviceCategory": category, "browser": browser}

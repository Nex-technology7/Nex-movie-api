"""Password hashing (scrypt from the standard library: memory-hard, no extra dependency) and password policy."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re

N_LOG2, R, P = 15, 8, 1   # 32 MiB, ~100 ms per hash
COMMON = {"password", "password1", "passw0rd", "123456789", "1234567890", "qwertyuiop", "qwerty123", "letmein123", "iloveyou12", "welcome123", "admin12345",
          "changeme123", "abcdefghij", "11111111111", "0123456789", "password12", "password123", "1q2w3e4r5t", "monkey1234", "dragon1234"}
EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=2 ** N_LOG2, r=R, p=P, maxmem=96 * 1024 * 1024, dklen=32)
    return f"scrypt${N_LOG2}${R}${P}${_b64(salt)}${_b64(dk)}"


def verify_password(password: str, stored: str | None) -> bool:
    """Constant-time compare. Absent/malformed hashes verify as False after doing the same amount of work (no user-enumeration timing)."""
    try:
        algo, n, r, pp, salt, dk = (stored or "").split("$")
        if algo != "scrypt" or not (10 <= int(n) <= 17):
            raise ValueError
        calc = hashlib.scrypt(password.encode(), salt=_unb64(salt), n=2 ** int(n), r=int(r), p=int(pp), maxmem=96 * 1024 * 1024, dklen=32)
        return hmac.compare_digest(calc, _unb64(dk))
    except Exception:
        hashlib.scrypt(password.encode(), salt=b"timing-equaliser", n=2 ** N_LOG2, r=R, p=P, maxmem=96 * 1024 * 1024, dklen=32)
        return False


def normalize_email(email: str) -> str:
    e = (email or "").strip().lower()
    if len(e) > 254 or not EMAIL_RE.match(e):
        raise ValueError("Enter a valid email address.")
    return e


def policy_errors(password: str, email: str = "", min_length: int = 10) -> list[str]:
    errs = []
    if len(password) < min_length:
        errs.append(f"Use at least {min_length} characters.")
    if len(password) > 128:
        errs.append("Use at most 128 characters.")
    if password.lower() in COMMON or len(set(password)) < 4:
        errs.append("That password is too common or too repetitive.")
    local = (email or "").split("@")[0].lower()
    if len(local) >= 4 and local in password.lower():
        errs.append("Do not include your email name in the password.")
    if password != password.strip() and not password.strip():
        errs.append("Password cannot be only spaces.")
    return errs

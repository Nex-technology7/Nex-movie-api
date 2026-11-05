"""GitHub OAuth flow logic, independent of the web framework. State is random, single-use, expires in 10 minutes, is bound to the
browser by a cookie (login-CSRF protection) and is verified in constant time before the code is exchanged."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from urllib.parse import urlencode

import anyio

from .github import AUTHORIZE, SCOPE, GitHubError

NEXT_RE = re.compile(r"^/[A-Za-z0-9#/_\-.?=&%]{0,200}$")
STATE_TTL = 600
MAX_IDENTITIES = 3


class OAuthError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def safe_next(value: str | None) -> str:
    """Open-redirect guard: only same-site absolute paths."""
    return value if value and NEXT_RE.match(value) and not value.startswith("//") else "/#/overview"


def begin(store, settings, github, mode: str, uid: str | None, next_path: str | None, now_ts: float) -> tuple[str, str]:
    state = secrets.token_urlsafe(32)
    store.set("oauth_states", hashlib.sha256(state.encode()).hexdigest(), {"mode": mode, "uid": uid, "next": safe_next(next_path), "createdAt": now_ts, "expireAt": now_ts + STATE_TTL})
    q = urlencode({"client_id": settings.github_client_id, "redirect_uri": github.redirect_uri(), "scope": SCOPE, "state": state, "allow_signup": "true"})
    return f"{AUTHORIZE}?{q}", state


def _consume_state(store, state: str, now_ts: float) -> dict:
    sid = hashlib.sha256(state.encode()).hexdigest()

    def fn(tx):
        d = tx.get("oauth_states", sid)
        if d:
            tx.delete("oauth_states", sid)  # single use: replay of the same callback fails
        return d

    d = store.transact(fn)
    if not d or d["expireAt"] < now_ts:
        raise OAuthError("state_invalid", "The sign-in attempt expired or was already used. Please try again.")
    return d


async def complete(store, settings, github, code: str | None, state: str | None, cookie_state: str | None, now_ts: float, ip: str, device: dict) -> dict:
    if not code or not state or not cookie_state or not hmac.compare_digest(state.encode(), cookie_state.encode()):
        raise OAuthError("state_mismatch", "Sign-in could not be verified (state mismatch). Please start again.")
    st = await anyio.to_thread.run_sync(_consume_state, store, state, now_ts)
    try:
        token = await github.exchange_code(code)
        prof = await github.fetch_profile(token)
    except GitHubError as e:
        raise OAuthError("github_error", str(e))
    gid, mode = prof["id"], st["mode"]

    def fn(tx):
        ident = tx.get("identities", f"gh_{gid}")
        if mode == "link":
            user = tx.get("users", st["uid"]) if st.get("uid") else None
            if not user or user.get("status") != "active":
                return {"error": ("not_signed_in", "You must be signed in to link an account.")}
            if ident and ident["uid"] != user["uid"]:
                return {"error": ("identity_in_use", "That GitHub account already belongs to another user. Accounts are never merged automatically.")}
            if not ident:
                if len(user.get("identities", [])) >= MAX_IDENTITIES:
                    return {"error": ("too_many_identities", f"At most {MAX_IDENTITIES} GitHub accounts can be linked.")}
                user.setdefault("identities", []).append({"provider": "github", "id": gid, "login": prof["login"]})
                tx.set("identities", f"gh_{gid}", {"uid": user["uid"], "login": prof["login"], "linkedAt": now_ts})
                tx.set("users", user["uid"], user)
            return {"uid": user["uid"], "next": st["next"], "mode": "link", "created": False}
        # ---- login ----
        elow = (prof["email"] or "").lower()
        holder = tx.get("emails", elow) if elow else None
        hu = tx.get("users", holder["uid"]) if holder else None
        created, user = False, None
        if ident:
            user = tx.get("users", ident["uid"])
        elif hu and hu.get("emailVerified") is True and hu.get("status") == "active":
            # Same mailbox proven on BOTH sides (GitHub-verified email == locally verified email): attach this GitHub identity to that account.
            user = hu
            user.setdefault("identities", []).append({"provider": "github", "id": gid, "login": prof["login"]})
            tx.set("identities", f"gh_{gid}", {"uid": user["uid"], "login": prof["login"], "linkedAt": now_ts})
        if user is None:
            if hu and hu.get("emailVerified") is not True:
                tx.delete("users", hu["uid"])        # unverified password registration squatting on this address: discard it (pre-hijacking defence)
                holder = None
            uid = "usr_" + secrets.token_hex(8)
            user, created = {"uid": uid, "planId": "free", "planSource": "default", "status": "active", "createdAt": now_ts,
                             "identities": [{"provider": "github", "id": gid, "login": prof["login"]}]}, True
            tx.set("identities", f"gh_{gid}", {"uid": uid, "login": prof["login"], "linkedAt": now_ts})
        if user.get("status") != "active":
            return {"error": ("account_suspended", "This account is suspended.")}
        user.update({"displayName": prof["name"], "photoURL": prof["avatar"], "lastLoginAt": now_ts, "lastMaskedIp": ip, "lastDeviceCategory": device["deviceCategory"], "lastBrowser": device["browser"]})
        for i in user["identities"]:
            if i["id"] == gid:
                i["login"] = prof["login"]
        if prof["email"]:  # only a VERIFIED GitHub email is ever accepted; it marks the account's email as verified
            user["email"], user["emailLower"], user["emailVerified"] = prof["email"], elow, True
            if holder is None or holder["uid"] == user["uid"]:
                tx.set("emails", elow, {"uid": user["uid"]})
        user.setdefault("email", None)
        user.setdefault("emailLower", "")
        user.setdefault("emailVerified", False)
        tx.set("users", user["uid"], user)
        return {"uid": user["uid"], "next": st["next"], "mode": "login", "created": created}

    res = await anyio.to_thread.run_sync(store.transact, fn)
    if "error" in res:
        raise OAuthError(*res["error"])
    return res


def unlink(store, uid: str, gid: str) -> None:
    def fn(tx):
        u = tx.get("users", uid)
        if not u:
            return "missing"
        if len(u.get("identities", [])) <= 1:
            return "last"
        if not any(i["id"] == gid for i in u["identities"]):
            return "unknown"
        u["identities"] = [i for i in u["identities"] if i["id"] != gid]
        tx.set("users", uid, u)
        tx.delete("identities", f"gh_{gid}")
        return "ok"

    r = store.transact(fn)
    if r != "ok":
        raise OAuthError({"last": "last_identity", "unknown": "identity_not_found", "missing": "not_found"}[r],
                         {"last": "You cannot remove your only sign-in method.", "unknown": "That account is not linked.", "missing": "User not found."}[r])


def is_admin(settings, user: dict) -> bool:
    """Admin (always evaluated server-side from stored data, never from request input):
      * a role stored by an existing admin, or
      * a GitHub identity listed in ADMIN_GITHUB_IDS / ADMIN_GITHUB_LOGINS, or
      * a VERIFIED email address listed in ADMIN_BOOTSTRAP_EMAIL. `emailVerified` is set only by GitHub's verified-email list, by
        clicking an emailed verification link, or by a completed password reset; it is never taken from client input, and an
        unverified registration (even with an allow-listed address) gets nothing."""
    if user.get("role") == "admin":
        return True
    if user.get("emailVerified") is True and (user.get("emailLower") or "") in settings.admin_bootstrap_emails and user.get("status") == "active":
        return True
    for i in user.get("identities", []):
        if i["id"] in settings.admin_github_ids or (i.get("login") or "").lower() in settings.admin_github_logins:
            return True
    return False

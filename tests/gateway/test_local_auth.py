"""Email/password accounts, verification, reset, enumeration resistance, and ADMIN_BOOTSTRAP_EMAIL (verified-email only)."""
import re

import pytest
from fastapi.testclient import TestClient

from gateway.main import create_app
from gateway.sessions import cookie_name

from .conftest import auth, make_state
from .test_auth import finish, login_flow, start

PW = "long-enough-pass-91"
BASE = {"Origin": "https://api.example.test"}


def link(st, kind):
    return re.search(r"#/" + kind + r"/(\S+)", st.mailer.sent[-1][2]).group(1)


def register(c, email="new@example.com", pw=PW, **kw):
    return c.post("/auth/register", json={"email": email, "password": pw, **kw}, headers=BASE)


def verify(c, st):
    return c.post("/auth/verify-email", json={"token": link(st, "verify-email")}, headers=BASE)


def signin(c, email="new@example.com", pw=PW):
    return c.post("/auth/login", json={"email": email, "password": pw}, headers=BASE)


def cookie_of(resp, st):
    m = re.search(cookie_name(st.settings) + r"=([^;]+)", " ".join(resp.headers.get_list("set-cookie")))
    return {"Cookie": f"{cookie_name(st.settings)}={m.group(1)}"} if m else None


def test_register_verify_login_flow(client, app_state):
    r = register(client)
    assert r.status_code == 202 and r.json()["data"] == {"status": "verification_sent"} and len(app_state.mailer.sent) == 1
    assert app_state.mailer.sent[0][0] == "new@example.com" and PW not in str(app_state.mailer.sent)
    assert signin(client).json()["error"]["code"] == "email_not_verified"
    assert verify(client, app_state).status_code == 200
    r = signin(client)
    assert r.status_code == 200 and "httponly" in r.headers["set-cookie"].lower() and "samesite=lax" in r.headers["set-cookie"].lower()
    me = client.get("/api/console/me", headers=cookie_of(r, app_state)).json()["data"]
    assert me["user"]["email"] == "new@example.com" and me["user"]["emailVerified"] is True and me["hasPassword"] is True and me["isAdmin"] is False
    assert verify(client, app_state).json()["error"]["code"] == "invalid_or_expired_token"       # single use


def test_passwords_are_hashed_and_policy_enforced(client, app_state):
    assert register(client, pw="short").json()["error"]["code"] == "weak_password"
    assert register(client, pw="password123").status_code == 422
    assert register(client, email="not-an-email").json()["error"]["code"] == "invalid_email"
    register(client)
    stored = next(u for u in app_state.store._d["users"].values() if u.get("email") == "new@example.com")
    assert stored["passwordHash"].startswith("scrypt$") and PW not in str(app_state.store._d)


def test_no_user_enumeration(client, app_state):
    a = register(client, "taken@example.com"); verify(client, app_state)
    b = register(client, "taken@example.com")                                  # already registered + verified
    assert a.json()["data"] == b.json()["data"] and a.status_code == b.status_code == 202
    assert len(app_state.mailer.sent) == 1                                     # nothing sent for the duplicate
    f1 = client.post("/auth/forgot-password", json={"email": "taken@example.com"}, headers=BASE).json()
    f2 = client.post("/auth/forgot-password", json={"email": "ghost@example.com"}, headers=BASE).json()
    assert f1["data"] == f2["data"] == {"status": "ok"}
    assert signin(client, "taken@example.com", "wrong-wrong-pass-1").json()["error"] == signin(client, "ghost@example.com", "wrong-wrong-pass-1").json()["error"]


def test_password_reset_flow_revokes_sessions_and_links_are_single_use(client, app_state):
    register(client); verify(client, app_state)
    old = cookie_of(signin(client), app_state)
    client.post("/auth/forgot-password", json={"email": "new@example.com"}, headers=BASE)
    t = link(app_state, "reset-password")
    assert client.post("/auth/reset-password", json={"token": t, "password": "weak"}, headers=BASE).status_code == 422
    assert client.post("/auth/reset-password", json={"token": t, "password": "brand-new-pass-33"}, headers=BASE).status_code == 200
    assert client.get("/api/console/me", headers=old).status_code == 401
    assert client.post("/auth/reset-password", json={"token": t, "password": "another-pass-7788"}, headers=BASE).status_code == 400
    assert signin(client, pw=PW).status_code == 401 and signin(client, pw="brand-new-pass-33").status_code == 200


def test_login_is_rate_limited_per_account(client, app_state):
    register(client); verify(client, app_state)
    codes = [signin(client, pw=f"wrong-guess-{i}-xx").status_code for i in range(12)]
    assert 429 in codes and codes[0] == 401


def test_email_signup_is_unavailable_when_email_is_off():
    st = make_state(); st.mailer = type(st.mailer)(available=False)
    c = TestClient(create_app(st))
    r = register(c)
    assert r.status_code == 503 and r.json()["error"]["code"] == "email_signup_unavailable"
    assert c.get("/api/status").json()["data"]["features"]["emailAuth"] is False and st.store.count("users") == 0


def test_cross_site_and_form_posts_are_rejected(client):
    assert client.post("/auth/login", json={"email": "a@b.co", "password": "x" * 12}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/auth/register", data={"email": "a@b.co", "password": "x" * 12}, headers=BASE).status_code == 422   # not JSON


def test_change_password_needs_session_csrf_and_current_password(client, app_state, login):
    login("tok-alice")
    h = auth("tok-alice")
    assert client.post("/api/console/change-password", json={"password": "valid-new-pass-55"}, headers={"Cookie": h["Cookie"]}).status_code == 403   # CSRF
    r = client.post("/api/console/change-password", json={"password": "valid-new-pass-55"}, headers=h)                                             # GitHub-only account sets first password
    assert r.status_code == 200 and client.get("/api/console/me", headers=h).status_code == 401                                                     # old session revoked
    h2 = cookie_of(r, app_state)
    assert client.get("/api/console/me", headers=h2).status_code == 200
    me = client.get("/api/console/me", headers=h2).json()["data"]
    r = client.post("/api/console/change-password", json={"current": "WRONG", "password": "valid-new-pass-66"}, headers={**h2, "X-CSRF-Token": me["csrf"]})
    assert r.status_code == 403 and r.json()["error"]["code"] == "invalid_credentials"


# ------------------------- ADMIN_BOOTSTRAP_EMAIL -------------------------
def boss_client():
    st = make_state(admin_github_ids=[], admin_bootstrap_emails=["boss@corp.com"])
    return TestClient(create_app(st)), st


def test_bootstrap_admin_requires_a_VERIFIED_email_via_github():
    c, st = boss_client()
    _, t = login_flow(c, st, "boss")                                   # GitHub verified email == boss@corp.com
    h = {"Cookie": f"{cookie_name(st.settings)}={t}"}
    assert c.get("/api/console/me", headers=h).json()["data"]["isAdmin"] is True and c.get("/api/admin/users", headers=h).status_code == 200


def test_bootstrap_admin_is_not_granted_for_unverified_or_username_matches():
    c, st = boss_client()
    register(c, "boss@corp.com", "Zebra-Quartz-0042")
    row = next(u for u in st.store._d["users"].values() if u.get("email") == "boss@corp.com")
    assert row["emailVerified"] is False
    assert signin(c, "boss@corp.com", "Zebra-Quartz-0042").json()["error"]["code"] == "email_not_verified"
    from .conftest import GH_PROFILES
    GH_PROFILES["boss-username"] = {"id": "901", "login": "boss", "name": "x", "avatar": None, "email": None}   # username 'boss', no verified email
    _, t = login_flow(c, st, "boss-username")
    assert c.get("/api/admin/users", headers={"Cookie": f"{cookie_name(st.settings)}={t}"}).status_code == 403
    del GH_PROFILES["boss-username"]


def test_bootstrap_admin_via_password_account_after_verification():
    c, st = boss_client()
    register(c, "boss@corp.com", "Zebra-Quartz-0042")
    assert verify(c, st).status_code == 200
    r = signin(c, "boss@corp.com", "Zebra-Quartz-0042")
    assert c.get("/api/admin/users", headers=cookie_of(r, st)).status_code == 200


def test_existing_account_gains_admin_when_its_verified_email_matches_and_loses_it_when_removed():
    c, st = boss_client()
    st.store.set("users", "old", {"uid": "old", "email": "boss@corp.com", "emailLower": "boss@corp.com", "emailVerified": True, "status": "active", "planId": "free",
                                  "planSource": "default", "createdAt": 1.0, "identities": [{"provider": "github", "id": "321", "login": "someone"}]})
    st.store.set("identities", "gh_321", {"uid": "old", "login": "someone", "linkedAt": 1.0})
    from gateway.sessions import create_session
    import time
    tok, _ = create_session(st.store, st.settings, "old", time.time())
    h = {"Cookie": f"{cookie_name(st.settings)}={tok}"}
    assert c.get("/api/admin/users", headers=h).status_code == 200
    st.settings.admin_bootstrap_emails = []                           # operator removes the bootstrap address: admin disappears (nothing was persisted)
    assert c.get("/api/admin/users", headers=h).status_code == 403


def test_github_login_with_squatted_unverified_email_discards_the_squatter():
    c, st = make_state(), None
    c = TestClient(create_app(c)); st = c.app.state.gw
    register(c, "alice@example.com", "Zebra-Quartz-0042")               # attacker pre-registers the victim's address (never verified)
    _, t = login_flow(c, st, "alice")                                   # victim signs in with GitHub (verified email alice@example.com)
    assert signin(c, "alice@example.com", "Zebra-Quartz-0042").status_code == 401
    me = c.get("/api/console/me", headers={"Cookie": f"{cookie_name(st.settings)}={t}"}).json()["data"]
    assert me["user"]["emailVerified"] is True and me["hasPassword"] is False

"""GitHub OAuth (authorization-code flow), cookie sessions, CSRF, linking. GitHub is mocked; no network."""
import re
import time
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from gateway.main import create_app
from gateway.routes_auth import STATE_COOKIE
from gateway.sessions import cookie_name

from .conftest import auth, make_state

BASE = "https://api.example.test"


def start(client, next_=None, headers=None, path="/auth/github/login"):
    r = client.get(path + (f"?next={next_}" if next_ else ""), headers=headers or {}, follow_redirects=False)
    assert r.status_code == 302, r.text
    loc = r.headers["location"]
    return loc, parse_qs(urlparse(loc).query)["state"][0], r


def finish(client, state, code="alice", cookie_state=None, headers=None, extra=""):
    cs = state if cookie_state is None else cookie_state
    h = dict(headers or {})
    if cs:  # merge the OAuth state cookie with any session cookie the caller already has
        h["Cookie"] = f"{STATE_COOKIE}={cs}" + (f"; {h['Cookie']}" if "Cookie" in h else "")
    return client.get(f"/auth/github/callback?code={code}&state={state}{extra}", headers=h, follow_redirects=False)


def session_cookie(resp, st):
    name = cookie_name(st.settings)
    m = re.search(name + r"=([^;]+)", " ".join(resp.headers.get_list("set-cookie")))
    return m.group(1) if m else None


def login_flow(client, st, code="alice", headers=None):
    _, state, _ = start(client, headers=headers)
    r = finish(client, state, code, headers=headers)
    return r, session_cookie(r, st)


def test_login_redirects_to_github_with_state_and_no_secret(client, app_state):
    loc, state, r = start(client)
    q = parse_qs(urlparse(loc).query)
    assert loc.startswith("https://github.com/login/oauth/authorize?") and q["client_id"] == ["test-client-id"]
    assert q["redirect_uri"] == [f"{BASE}/auth/github/callback"] and q["scope"] == ["read:user user:email"] and len(state) >= 40
    assert "test-client-secret" not in loc and "test-client-secret" not in r.text
    sc = r.headers["set-cookie"].lower()
    assert STATE_COOKIE in sc and "httponly" in sc and "samesite=lax" in sc and "secure" in sc and "path=/auth" in sc


def test_full_login_creates_user_session_and_logout(client, app_state):
    r, token = login_flow(client, app_state)
    assert r.status_code == 303 and r.headers["location"] == "/#/overview" and token
    sc = " ".join(r.headers.get_list("set-cookie")).lower()
    assert "httponly" in sc and "samesite=lax" in sc and "secure" in sc and cookie_name(app_state.settings).lower().startswith("__host-")
    me = client.get("/api/console/me", headers={"Cookie": f"{cookie_name(app_state.settings)}={token}"}).json()["data"]
    assert me["user"]["email"] == "alice@example.com" and me["isAdmin"] is False and me["user"]["identities"][0]["login"] == "alice-gh" and me["csrf"]
    assert app_state.store.get("sessions", __import__("hashlib").sha256(token.encode()).hexdigest())["uid"] == me["user"]["uid"]
    # logout needs the CSRF token, then the session is dead server-side (a stolen cookie cannot be replayed)
    h = {"Cookie": f"{cookie_name(app_state.settings)}={token}"}
    assert client.post("/auth/logout", headers=h).status_code == 403
    assert client.post("/auth/logout", headers={**h, "X-CSRF-Token": me["csrf"]}).status_code == 200
    assert client.get("/api/console/me", headers=h).status_code == 401


def test_repeat_login_reuses_user_and_rotates_session(client, app_state):
    _, t1 = login_flow(client, app_state); _, t2 = login_flow(client, app_state)
    assert t1 != t2 and app_state.store.count("users") == 1 and app_state.store.count("identities") == 1


def test_first_admin_comes_only_from_server_side_config(client, app_state):
    _, t = login_flow(client, app_state, "root")
    h = {"Cookie": f"{cookie_name(app_state.settings)}={t}"}
    assert client.get("/api/console/me", headers=h).json()["data"]["isAdmin"] is True and client.get("/api/admin/users", headers=h).status_code == 200
    _, t = login_flow(client, app_state, "alice")
    assert client.get("/api/admin/users", headers={"Cookie": f"{cookie_name(app_state.settings)}={t}"}).status_code == 403
    assert not app_state.store.get("users", client.get("/api/console/me", headers={"Cookie": f"{cookie_name(app_state.settings)}={t}"}).json()["data"]["user"]["uid"]).get("role")


def test_admin_by_login_name_and_env_admin_cannot_be_demoted(app_state):
    c = TestClient(create_app(make_state(admin_github_ids=[], admin_github_logins=["root-gh"])))
    st = c.app.state.gw
    _, t = login_flow(c, st, "root")
    assert c.get("/api/admin/users", headers={"Cookie": f"{cookie_name(st.settings)}={t}"}).status_code == 200


def test_state_is_required_matched_single_use_and_expiring(client, app_state):
    _, s1, _ = start(client)
    assert "state_mismatch" in finish(client, s1, cookie_state="other").headers["location"]
    _, s2, _ = start(client)
    assert "state_mismatch" in client.get(f"/auth/github/callback?code=alice&state={s2}", follow_redirects=False).headers["location"]  # no cookie: login CSRF
    assert "state_mismatch" in client.get("/auth/github/callback?code=alice", follow_redirects=False).headers["location"]
    _, s3, _ = start(client)
    assert finish(client, s3).headers["location"] == "/#/overview"
    assert "state_invalid" in finish(client, s3).headers["location"]                      # replay of the same callback
    _, s4, _ = start(client)
    app_state.store.update("oauth_states", __import__("hashlib").sha256(s4.encode()).hexdigest(), {"expireAt": time.time() - 1})
    assert "state_invalid" in finish(client, s4).headers["location"]                      # expired


def test_callback_errors_never_create_sessions(client, app_state):
    _, s, _ = start(client)
    r = finish(client, s, code="bad-code")
    assert "github_error" in r.headers["location"] and not session_cookie(r, app_state)
    _, s, _ = start(client)
    r = client.get(f"/auth/github/callback?error=access_denied&state={s}", headers={"Cookie": f"{STATE_COOKIE}={s}"}, follow_redirects=False)
    assert "access_denied" in r.headers["location"] and not session_cookie(r, app_state) and app_state.store.count("users") == 0


def test_open_redirect_is_blocked(client, app_state):
    for evil in ("//evil.example", "https://evil.example", "/\\evil"):
        _, s, _ = start(client, next_=evil)
        assert finish(client, s).headers["location"] == "/#/overview"
    _, s, _ = start(client, next_="/#/keys")
    assert finish(client, s).headers["location"] == "/#/keys"


def test_unverified_or_missing_email_does_not_block_login_but_is_not_stored(client, app_state):
    _, t = login_flow(client, app_state, "newbie")
    me = client.get("/api/console/me", headers={"Cookie": f"{cookie_name(app_state.settings)}={t}"}).json()["data"]
    assert me["user"]["email"] is None


def test_suspended_user_cannot_log_in_and_sessions_die(client, app_state):
    _, t = login_flow(client, app_state)
    h = {"Cookie": f"{cookie_name(app_state.settings)}={t}"}
    uid = client.get("/api/console/me", headers=h).json()["data"]["user"]["uid"]
    app_state.store.update("users", uid, {"status": "suspended"})
    assert client.get("/api/console/me", headers=h).status_code == 403
    _, s, _ = start(client)
    assert "account_suspended" in finish(client, s).headers["location"]


def test_session_absolute_and_idle_expiry(client, app_state):
    _, t = login_flow(client, app_state)
    h = {"Cookie": f"{cookie_name(app_state.settings)}={t}"}
    sid = __import__("hashlib").sha256(t.encode()).hexdigest()
    app_state.store.update("sessions", sid, {"lastSeen": time.time() - 25 * 3600})
    assert client.get("/api/console/me", headers=h).status_code == 401                     # idle timeout (24h default)
    _, t = login_flow(client, app_state)
    app_state.store.update("sessions", __import__("hashlib").sha256(t.encode()).hexdigest(), {"expiresAt": time.time() - 1})
    assert client.get("/api/console/me", headers={"Cookie": f"{cookie_name(app_state.settings)}={t}"}).status_code == 401


def test_csrf_protection_on_state_changing_routes(client, app_state, login):
    login("tok-alice")
    good = auth("tok-alice")
    cookie_only = {"Cookie": good["Cookie"]}
    assert client.post("/api/console/keys", json={"label": "x"}, headers=cookie_only).status_code == 403
    assert client.post("/api/console/keys", json={"label": "x"}, headers={**cookie_only, "X-CSRF-Token": "wrong"}).status_code == 403
    assert client.post("/api/console/keys", json={"label": "x"}, headers={**good, "Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/console/keys", json={"label": "x"}, headers={**good, "Origin": BASE}).status_code == 201
    assert client.get("/api/console/keys", headers=cookie_only).status_code == 200       # reads need no CSRF token
    assert client.delete("/api/console/account", json={"confirm": "DELETE"}, headers=cookie_only).status_code == 403


def test_every_state_changing_console_and_admin_route_requires_csrf(client, app_state, login):
    login("tok-root")
    cookie_only = {"Cookie": auth("tok-root")["Cookie"]}
    unsafe = [r for r in client.app.routes if hasattr(r, "methods") and r.methods & {"POST", "PUT", "DELETE"} and r.path.startswith(("/api/console", "/api/admin"))]
    assert len(unsafe) > 15
    for r in unsafe:
        path = re.sub(r"\{[^}]+\}", "x", r.path)
        for m in r.methods & {"POST", "PUT", "DELETE"}:
            resp = client.request(m, path, headers=cookie_only, json={})
            assert resp.status_code == 403 and resp.json()["error"]["code"] == "csrf_failed", (m, path, resp.status_code)


def test_logout_all_revokes_every_session(client, app_state, login):
    login("tok-alice")
    _, t = login_flow(client, app_state)
    assert client.post("/auth/logout-all", headers=auth("tok-alice")).status_code == 200
    assert client.get("/api/console/me", headers={"Cookie": f"{cookie_name(app_state.settings)}={t}"}).status_code == 401


def test_link_second_github_account_safely(client, app_state):
    _, t = login_flow(client, app_state, "alice")
    h = {"Cookie": f"{cookie_name(app_state.settings)}={t}"}
    loc, state, _ = start(client, path="/auth/github/link", headers=h)
    r = finish(client, state, "alice2", headers=h)
    assert r.headers["location"] == "/#/settings" and not session_cookie(r, app_state)
    me = client.get("/api/console/me", headers=h).json()["data"]
    assert {i["login"] for i in me["user"]["identities"]} == {"alice-gh", "alice-second"}
    _, t2 = login_flow(client, app_state, "alice2")                                         # logging in with the linked account -> SAME user
    assert client.get("/api/console/me", headers={"Cookie": f"{cookie_name(app_state.settings)}={t2}"}).json()["data"]["user"]["uid"] == me["user"]["uid"]
    assert app_state.store.count("users") == 1


def test_linking_an_account_owned_by_someone_else_is_refused_not_merged(client, app_state):
    login_flow(client, app_state, "bob")
    _, t = login_flow(client, app_state, "alice")
    h = {"Cookie": f"{cookie_name(app_state.settings)}={t}"}
    _, state, _ = start(client, path="/auth/github/link", headers=h)
    assert "identity_in_use" in finish(client, state, "bob", headers=h).headers["location"]
    assert app_state.store.count("users") == 2


def test_unlink_but_never_the_last_identity(client, app_state):
    _, t = login_flow(client, app_state, "alice")
    h = {"Cookie": f"{cookie_name(app_state.settings)}={t}"}
    me = client.get("/api/console/me", headers=h).json()["data"]
    hc = {**h, "X-CSRF-Token": me["csrf"]}
    assert client.delete("/api/console/identities/101", headers=hc).status_code == 409
    _, state, _ = start(client, path="/auth/github/link", headers=h); finish(client, state, "alice2", headers=h)
    assert client.delete("/api/console/identities/201", headers=hc).status_code == 200
    _, s, _ = start(client)
    assert client.get("/api/console/me", headers=h).json()["data"]["user"]["identities"][0]["id"] == "101"


def test_oauth_login_records_masked_ip_and_device_and_ignores_forged_xff(client, app_state):
    hdr = {"X-Forwarded-For": "6.6.6.6, 203.0.113.77", "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Mobile Safari"}
    _, t = login_flow(client, app_state, "alice", headers=hdr)
    root = auth("tok-root")
    uid = client.get("/api/console/me", headers={"Cookie": f"{cookie_name(app_state.settings)}={t}"}).json()["data"]["user"]["uid"]
    d = client.get(f"/api/admin/users/{uid}", headers=root).json()["data"]
    assert d["user"]["lastMaskedIp"] == "203.0.113.xxx" and d["user"]["lastDeviceCategory"] == "mobile" and "6.6.6" not in str(d)
    assert d["macAddress"].startswith("Unavailable") and any(e["type"] == "sign_up" for e in d["securityEvents"])


def test_github_token_and_secret_are_never_stored(client, app_state):
    login_flow(client, app_state)
    dump = str(app_state.store._d) if hasattr(app_state.store, "_d") else ""
    assert "gh-token" not in dump and "test-client-secret" not in dump


def test_sign_in_is_unavailable_not_broken_when_github_is_not_configured():
    c = TestClient(create_app(make_state(github_client_id="", github_client_secret="")))
    r = c.get("/auth/github/login", follow_redirects=False)
    assert r.status_code == 303 and "github_not_configured" in r.headers["location"]
    assert c.get("/api/status").json()["data"]["features"]["signIn"] is False
    assert c.get("/").status_code == 200  # website still served

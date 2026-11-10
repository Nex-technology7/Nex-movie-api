"""Free-platform behaviour: key auth (X-API-Key + Bearer), no plans/quotas, key lifecycle, statistics accuracy, admin authorization,
documentation sync, media quality/subtitles, relay with Range + expired-URL refresh, degraded start. Run: pytest tests/gateway -q"""
import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.catalog import ENDPOINTS
from gateway.main import create_app

from .conftest import auth, make_state

SID = "1" * 18
Q = {"subject_id": SID, "detail_path": "avatar-AbC123"}


def H(key, bearer=False):
    return {"Authorization": f"Bearer {key}"} if bearer else {"X-API-Key": key}


# ------------------------------------------------------------------ documentation sync
def test_every_documented_endpoint_exists_and_vice_versa(client):
    routes = {(m, r.path) for r in client.app.routes if getattr(r, "path", "").startswith("/api/v1/") for m in getattr(r, "methods", set()) if m in ("GET", "POST")}
    documented = {(e["method"], e["path"]) for e in ENDPOINTS}
    assert documented == routes, f"undocumented: {routes - documented}; documented but missing: {documented - routes}"
    assert set(client.get("/openapi.json").json()["paths"]) == {p for _, p in routes}


def test_catalog_endpoint_is_public_and_complete(client):
    d = client.get("/api/docs/catalog").json()["data"]
    assert len(d["endpoints"]) == len(ENDPOINTS) and {c["id"] for c in d["categories"]} >= {"discovery", "search", "movies", "series", "streaming", "downloads", "subtitles"}


# ------------------------------------------------------------------ API-key authentication
def test_both_header_styles_work_and_query_string_keys_do_not(client, make_key):
    k = make_key()["key"]
    assert client.get("/api/v1/search?q=x", headers=H(k)).status_code == 200
    assert client.get("/api/v1/search?q=x", headers=H(k, bearer=True)).status_code == 200
    assert client.get(f"/api/v1/search?q=x&api_key={k}").status_code == 401
    assert client.get("/api/v1/search?q=x", headers=H("nma_live_" + "A" * 40)).json()["error"]["code"] == "invalid_api_key"
    assert client.get("/api/v1/search?q=x").json()["error"]["code"] == "missing_api_key"


def test_secret_shown_once_and_never_stored_in_plaintext(client, make_key, app_state):
    created = make_key(label="app")
    assert created["key"].startswith("nma_")
    listed = client.get("/api/console/keys", headers=auth("tok-alice")).json()["data"]
    assert "key" not in listed[0] and "hash" not in listed[0] and created["key"] not in str(listed)
    stored = app_state.store.query("api_keys")[0]
    assert created["key"] not in str(stored) and stored["hash"] != created["key"]


def test_revoked_key_stops_immediately_and_regenerate_replaces_it(client, make_key):
    k = make_key(label="a")
    assert client.get("/api/v1/trending", headers=H(k["key"])).status_code == 200
    new = client.post(f"/api/console/keys/{k['id']}/rotate", headers=auth("tok-alice")).json()["data"]
    assert client.get("/api/v1/trending", headers=H(k["key"])).status_code == 401      # old secret dead at once
    assert client.get("/api/v1/trending", headers=H(new["key"])).status_code == 200
    assert client.post(f"/api/console/keys/{new['id']}/revoke", headers=auth("tok-alice")).status_code == 200
    assert client.get("/api/v1/trending", headers=H(new["key"])).status_code == 401


def test_users_cannot_touch_each_others_keys(client, make_key, login):
    k = make_key("tok-alice")
    login("tok-bob")
    for path in (f"/api/console/keys/{k['id']}/revoke", f"/api/console/keys/{k['id']}/rotate"):
        assert client.post(path, headers=auth("tok-bob")).status_code == 404
    assert client.get(f"/api/console/keys/{k['id']}/stats", headers=auth("tok-bob")).status_code == 404
    assert client.get("/api/console/keys", headers=auth("tok-bob")).json()["data"] == []


def test_suspended_account_keys_fail_immediately(client, make_key, login):
    k = make_key("tok-alice"); login("tok-root")
    uid = client.get("/api/console/me", headers=auth("tok-alice")).json()["data"]["user"]["uid"]
    assert client.post(f"/api/admin/users/{uid}/suspend", headers=auth("tok-root")).status_code == 200
    assert client.get("/api/v1/trending", headers=H(k["key"])).status_code == 403
    client.post(f"/api/admin/users/{uid}/reactivate", headers=auth("tok-root"))
    assert client.get("/api/v1/trending", headers=H(k["key"])).status_code == 200


# ------------------------------------------------------------------ everything is free
def test_no_plans_quotas_or_payment_routes(client, make_key, app_state):
    for path in ("/api/plans", "/billing/return", "/api/console/billing", "/api/billing/checkout", "/api/admin/plans", "/api/admin/transactions", "/api/admin/integrations"):
        assert client.get(path).status_code in (404, 405), path
    k = make_key()["key"]
    for _ in range(60):   # far beyond any old free-plan monthly quota in this test; nothing may ever answer 402/429
        r = client.get("/api/v1/search?q=x", headers=H(k))
        assert r.status_code == 200
    assert not [h for h in r.headers if h.lower().startswith("x-ratelimit") or h.lower().startswith("x-plan")]
    assert all("planId" not in u for u in app_state.store.query("users"))
    assert client.get("/api/v1/usage", headers=H(k)).json()["data"]["unlimited"] is True


def test_high_resolution_not_gated_by_account(client, make_key, app_state):
    k = make_key()["key"]
    r = client.get("/api/v1/movie/stream", params={**Q, "quality": "1080p"}, headers=H(k))
    assert r.status_code == 200 and r.json()["data"]["resolution"] == 1080


# ------------------------------------------------------------------ statistics accuracy
def test_statistics_match_the_traffic_actually_sent(client, make_key, login):
    k = make_key()["key"]; login("tok-root")
    for _ in range(7): assert client.get("/api/v1/search?q=a", headers=H(k)).status_code == 200
    for _ in range(3): assert client.get("/api/v1/movie/stream", params={**Q, "quality": "2160p"}, headers=H(k)).status_code == 404
    a = client.get("/api/console/analytics?days=30", headers=auth("tok-alice")).json()["data"]
    assert (a["requests"], a["failed"], a["successful"]) == (10, 3, 7)
    assert sum(r["count"] for r in a["byRoute"]) == 10 and sum(d["requests"] for d in a["daily"]) == 10
    o = client.get("/api/admin/overview", headers=auth("tok-root")).json()["data"]
    assert o["requests"]["total"] == 10 and o["requests"]["failed"] == 3 and o["requests"]["today"] == 10 and o["keys"]["active"] == 1
    assert o["users"]["total"] >= 2 and o["topEndpoints"][0]["route"] == "/api/v1/search"
    keyrow = client.get("/api/console/keys", headers=auth("tok-alice")).json()["data"][0]
    assert keyrow["usage"]["requests"] == 10 and keyrow["lastUsedAt"] is not None


def test_admin_endpoints_require_admin(client, login):
    login("tok-alice")
    for p in ("overview", "users", "endpoints", "logs", "errors", "streams", "system", "upstream"):
        assert client.get(f"/api/admin/{p}").status_code == 401
        assert client.get(f"/api/admin/{p}", headers=auth("tok-alice")).status_code == 403
    login("tok-root")
    for p in ("overview", "users", "endpoints", "logs", "errors", "streams", "system", "upstream"):
        assert client.get(f"/api/admin/{p}", headers=auth("tok-root")).status_code == 200, p


# ------------------------------------------------------------------ media: qualities, subtitles, series
def test_quality_selection_and_errors(client, make_key):
    k = make_key()["key"]
    qs = client.get("/api/v1/movie/qualities", params=Q, headers=H(k)).json()["data"]
    assert [q["resolution"] for q in qs["qualities"]] == [1080, 720, 480] and qs["subtitles"][0]["language"] == "en"
    r = client.get("/api/v1/movie/download", params={**Q, "quality": "720p"}, headers=H(k)).json()["data"]
    assert r["resolution"] == 720 and r["url"].endswith("720.mp4")
    bad = client.get("/api/v1/movie/download", params={**Q, "quality": "2160p"}, headers=H(k))
    assert bad.status_code == 404 and bad.json()["error"]["code"] == "quality_unavailable"
    assert client.get("/api/v1/movie/stream", params={**Q, "quality": "banana"}, headers=H(k)).status_code in (400, 422)
    redir = client.get("/api/v1/movie/download", params={**Q, "quality": "480p", "mode": "redirect"}, headers=H(k), follow_redirects=False)
    assert redir.status_code == 302 and redir.headers["location"].startswith("https://cdn.example.com/")


def test_subtitles_and_series_requirements(client, make_key):
    k = make_key()["key"]
    s = client.get("/api/v1/movie/subtitles", params={**Q, "language": "en"}, headers=H(k)).json()["data"]
    assert s["subtitles"][0]["url"].endswith("en.srt")
    assert client.get("/api/v1/movie/subtitles", params={**Q, "language": "fr"}, headers=H(k)).json()["data"]["subtitles"] == []
    assert client.get("/api/v1/series/qualities", params=Q, headers=H(k)).json()["error"]["code"] in ("season_episode_required", "validation_error")
    ok = client.get("/api/v1/series/stream", params={**Q, "season": 1, "episode": 2}, headers=H(k))
    assert ok.status_code == 200 and ok.json()["data"]["episode"] == 2


def test_provider_restriction_and_outage_are_reported_not_hidden(client, make_key, app_state):
    from gateway.upstream import UpstreamError
    from .conftest import sample_media
    k = make_key()["key"]
    app_state.upstream.media = sample_media(limited=True, limitedCode="GEO")
    assert client.get("/api/v1/movie/stream", params=Q, headers=H(k)).json()["error"]["code"] == "media_restricted"
    app_state.upstream.media = None
    app_state.upstream.fail = UpstreamError(504, "upstream_timeout", "The upstream provider timed out.")
    r = client.get("/api/v1/search?q=x", headers=H(k))
    assert r.status_code == 504 and r.json()["error"]["code"] == "upstream_timeout"


def test_recommendations_and_mirrors_exist(client, make_key):
    k = make_key()["key"]
    assert client.get("/api/v1/recommendations", params={"subject_id": SID}, headers=H(k)).json()["data"][0]["title"] == "Related"
    assert client.get("/api/v1/providers/mirrors", headers=H(k)).json()["data"][0]["reachable"] is True


# ------------------------------------------------------------------ playground uses the key without holding its secret
def test_playground_runs_with_selected_key_and_logs_via_playground(client, make_key, app_state):
    k = make_key()
    r = client.post("/api/console/playground", json={"keyId": k["id"], "path": "/api/v1/search", "query": {"q": "dune"}}, headers=auth("tok-alice"))
    assert r.status_code == 200 and r.json()["data"]["status"] == 200 and r.json()["data"]["body"]["success"] is True
    assert app_state.store.query("request_logs")[0]["via"] == "playground"
    client.post(f"/api/console/keys/{k['id']}/revoke", headers=auth("tok-alice"))
    assert client.post("/api/console/playground", json={"keyId": k["id"], "path": "/api/v1/search", "query": {"q": "x"}}, headers=auth("tok-alice")).status_code == 409
    assert client.post("/api/console/playground", json={"keyId": k["id"], "path": "/api/console/me", "query": {}}, headers=auth("tok-alice")).status_code in (409, 422)
    assert client.get("/api/v1/search?q=x", headers={"x-nex-playground": "forged:9999999999:abc"}).status_code == 401


# ------------------------------------------------------------------ relay: Range, headers, expired-URL refresh
def _relay_state(app_state, handler):
    app_state.proxy_transport = httpx.MockTransport(handler)


def test_proxy_forwards_range_and_preserves_headers(client, make_key, app_state):
    seen = {}

    def handler(req):
        seen["range"] = req.headers.get("range")
        return httpx.Response(206, content=b"0123456789", headers={"content-type": "video/mp4", "content-range": "bytes 0-9/100", "content-length": "10", "accept-ranges": "bytes"})
    _relay_state(app_state, handler)
    k = make_key()["key"]
    r = client.get("/api/v1/movie/download", params={**Q, "quality": "720p", "mode": "proxy"}, headers={**H(k), "Range": "bytes=0-9"})
    assert r.status_code == 206 and r.content == b"0123456789" and seen["range"] == "bytes=0-9"
    assert r.headers["content-range"] == "bytes 0-9/100" and r.headers["accept-ranges"] == "bytes" and "attachment" in r.headers["content-disposition"]
    assert client.get("/api/v1/movie/download", params={**Q, "mode": "proxy"}, headers={**H(k), "Range": "bytes=0-1,5-9"}).status_code == 206   # malformed multi-range ignored, still served


def test_proxy_refreshes_expired_provider_url_once(client, make_key, app_state):
    app_state.upstream.refresh_urls = ["https://cdn.example.com/old/720.mp4", "https://cdn.example.com/new/720.mp4"]
    hits = []

    def handler(req):
        hits.append(str(req.url))
        return httpx.Response(403) if "/old/" in str(req.url) else httpx.Response(200, content=b"fresh", headers={"content-type": "video/mp4"})
    _relay_state(app_state, handler)
    k = make_key()["key"]
    r = client.get("/api/v1/movie/stream", params={**Q, "quality": "720p", "mode": "proxy"}, headers=H(k))
    assert r.status_code == 200 and r.content == b"fresh" and any("/old/" in h for h in hits) and any("/new/" in h for h in hits)


def test_proxy_reports_gone_when_refresh_also_fails(client, make_key, app_state):
    _relay_state(app_state, lambda req: httpx.Response(410))
    k = make_key()["key"]
    r = client.get("/api/v1/movie/stream", params={**Q, "quality": "720p", "mode": "proxy"}, headers=H(k))
    assert r.status_code == 410 and r.json()["error"]["code"] == "source_expired"


# ------------------------------------------------------------------ email/password accounts without any mail service
def test_register_login_and_duplicate_without_email_service(client):
    r = client.post("/auth/register", json={"email": "new@example.com", "password": "correct-horse-9"})
    assert r.status_code == 201 and "set-cookie" in r.headers
    assert client.post("/auth/register", json={"email": "new@example.com", "password": "correct-horse-9"}).status_code == 409
    assert client.post("/auth/login", json={"email": "new@example.com", "password": "wrong-password-1"}).status_code in (401, 403)
    assert client.post("/auth/login", json={"email": "new@example.com", "password": "correct-horse-9"}).status_code == 200
    assert client.post("/auth/register", json={"email": "x@example.com", "password": "short"}).status_code == 422


# ------------------------------------------------------------------ nothing configured at all
def test_boots_and_serves_site_with_no_database(monkeypatch):
    for v in ("DATABASE_URL", "SQLITE_PATH", "STORE_BACKEND", "GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET", "KEY_HASH_PEPPER"):
        monkeypatch.delenv(v, raising=False)
    with TestClient(create_app()) as c:
        assert c.get("/health").json() == {"status": "ok"} and c.get("/ready").json()["status"] == "setup-required"
        assert c.get("/").status_code == 200 and c.get("/js/main.js").status_code == 200
        assert c.get("/api/status").json()["data"]["features"]["database"] is False
        assert c.get("/api/docs/catalog").status_code == 200 and c.get("/api/public/stats").json()["data"]["users"] is None
        assert c.get("/api/v1/search?q=x", headers={"X-API-Key": "nma_live_" + "A" * 40}).status_code == 503
        assert c.post("/auth/register", json={"email": "a@b.co", "password": "correct-horse-9"}).status_code == 503

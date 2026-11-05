"""Streaming / download / quality API. The provider is mocked with the same data shape the real adapter returns; no network."""
import time

import httpx
import pytest

from .conftest import auth, make_state, sample_media
from fastapi.testclient import TestClient
from gateway.main import create_app
from gateway.upstream import UpstreamError

SID = "1" * 18
Q = f"subject_id={SID}&title=Avatar"
SQ = f"subject_id={SID}&title=Show&season=1&episode=2"


@pytest.fixture
def key(make_key):
    return make_key()["key"]


def H(key):
    return {"X-API-Key": key}


def set_plan(app_state, uid, plan):
    app_state.store.update("users", uid, {"planId": plan, "planSource": "manual", "planExpiresAt": None})


def used(client, tok="tok-alice"):
    return client.get("/api/console/usage", headers=auth(tok)).json()["data"]


def test_new_endpoints_are_documented_in_openapi(client):
    paths = client.get("/openapi.json").json()["paths"]
    for p in ("/api/v1/movie/search", "/api/v1/movie/details", "/api/v1/movie/qualities", "/api/v1/movie/stream", "/api/v1/movie/download",
              "/api/v1/series/search", "/api/v1/series/details", "/api/v1/series/episodes", "/api/v1/series/qualities", "/api/v1/series/stream", "/api/v1/series/download"):
        assert p in paths, p
    assert "quality" in [x["name"] for x in paths["/api/v1/movie/stream"]["get"]["parameters"]]


def test_all_protected_media_routes_require_a_valid_key(client):
    for p in ("/api/v1/movie/stream?" + Q, "/api/v1/series/download?" + SQ, "/api/v1/movie/qualities?" + Q, "/api/v1/series/episodes?detail_path=x&subject_id=" + SID):
        assert client.get(p).status_code == 401
        assert client.get(p, headers={"X-API-Key": "nma_live_" + "z" * 43}).status_code == 401


def test_qualities_lists_only_what_the_provider_returned_and_marks_plan_limits(client, key, app_state):
    set_plan(app_state, "alice", "starter")
    d = client.get(f"/api/v1/movie/qualities?{Q}", headers=H(key)).json()["data"]
    assert [q["quality"] for q in d["qualities"]] == ["1080p", "720p", "480p"] and d["planMaxQuality"] == "720p"
    byq = {q["quality"]: q for q in d["qualities"]}
    assert byq["1080p"]["allowedByPlan"] is False and byq["720p"]["allowedByPlan"] is True
    assert byq["720p"]["download"]["sizeBytes"] == 1_200_000_000 and byq["720p"]["download"]["format"] == "mp4" and byq["1080p"]["download"]["format"] == "mkv"
    assert byq["720p"]["stream"]["codec"] == "h264" and byq["720p"]["stream"]["bitrateKbpsEstimate"] == 1333
    assert "2160p" not in byq and "1440p" not in byq and "fps" not in str(d) and "frameRate" not in str(d)      # nothing invented
    assert d["subtitles"] == [{"language": "en", "name": "English"}]


def test_stream_defaults_to_best_quality_within_the_plan(client, key, app_state):
    d = client.get(f"/api/v1/movie/stream?{Q}", headers=H(key)).json()["data"]               # Free plan: cap 480p
    assert d["quality"] == "480p" and d["autoSelected"] is True and d["delivery"] == "direct" and d["url"].startswith("https://cdn.example.com/v/480.mp4")
    assert d["expiresAt"] == 2000000000 and d["subtitles"][0]["language"] == "en" and d["subtitles"][0]["url"].endswith("en.srt")
    set_plan(app_state, "alice", "pro")
    d = client.get(f"/api/v1/movie/stream?{Q}&quality=best", headers=H(key)).json()["data"]
    assert d["quality"] == "1080p" and d["format"] == "mkv"
    d = client.get(f"/api/v1/movie/stream?{Q}&quality=720p", headers=H(key)).json()["data"]
    assert d["quality"] == "720p" and d["source"] == "stream" and d["format"] == "m3u8" and d["adaptive"]["hls"]   # provider stream file preferred
    assert d["expiresAt"] is None and "expiryNote" in d                                                             # no expiry stated -> not invented


def test_unavailable_restricted_and_invalid_quality_are_explicit_errors_never_substituted(client, key, app_state):
    set_plan(app_state, "alice", "starter")
    r = client.get(f"/api/v1/movie/stream?{Q}&quality=2160p", headers=H(key))
    assert r.status_code == 404 and r.json()["error"]["code"] == "quality_unavailable" and r.json()["error"]["details"]["available"] == ["1080p", "720p", "480p"]
    r = client.get(f"/api/v1/movie/stream?{Q}&quality=1080p", headers=H(key))
    assert r.status_code == 403 and r.json()["error"]["code"] == "quality_restricted" and r.json()["error"]["details"]["allowed"] == ["720p", "480p"]
    r = client.get(f"/api/v1/movie/download?{Q}&quality=potato", headers=H(key))
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_quality"


def test_download_returns_real_metadata_and_is_a_plan_entitlement(client, key, app_state):
    r = client.get(f"/api/v1/movie/download?{Q}", headers=H(key))                                     # Free plan: downloads not included
    assert r.status_code == 403 and r.json()["error"]["code"] == "plan_restricted"
    assert used(client)["quota"]["used"] == 0                                                          # rejected requests are free
    set_plan(app_state, "alice", "starter")
    d = client.get(f"/api/v1/movie/download?{Q}&quality=720p", headers=H(key)).json()["data"]
    assert d["url"] == "https://cdn.example.com/v/720.mp4" and d["fileName"] == "Avatar (2009) 720p.mp4" and d["format"] == "mp4" and d["resolution"] == 720
    assert d["sizeBytes"] == 1_200_000_000 and d["size"] == "1.12 GB" and d["subtitles"] and d["availableQualities"][0]["quality"] == "1080p"
    assert client.get(f"/api/v1/movie/download?{Q}&quality=720p&filename=My%20Film", headers=H(key)).json()["data"]["fileName"] == "My Film 720p.mp4"


def test_series_needs_season_and_episode_and_passes_them_to_the_provider(client, key, app_state):
    set_plan(app_state, "alice", "starter")
    r = client.get(f"/api/v1/series/stream?subject_id={SID}&title=Show", headers=H(key))
    assert r.status_code == 422 and r.json()["error"]["code"] == "season_episode_required"
    d = client.get(f"/api/v1/series/download?{SQ}&quality=720p", headers=H(key)).json()["data"]
    assert d["season"] == 1 and d["episode"] == 2 and d["fileName"] == "Show S01E02 720p.mp4"
    assert (SID, "Show", "tv_series", 1, 2) in app_state.upstream.calls
    q = client.get(f"/api/v1/series/qualities?{SQ}", headers=H(key)).json()["data"]
    assert q["season"] == 1 and q["episode"] == 2


def test_series_episodes_endpoint(client, key):
    d = client.get(f"/api/v1/series/episodes?detail_path=show-abc&subject_id={SID}", headers=H(key)).json()["data"]
    assert d["seasons"][0]["episodeCount"] == 2 and d["seasons"][0]["episodes"][0]["resolutions"] == [480, 720]


def test_redirect_mode_hands_the_client_the_provider_url_without_proxying(client, key, app_state):
    set_plan(app_state, "alice", "starter")
    r = client.get(f"/api/v1/movie/stream?{Q}&quality=720p&mode=redirect", headers=H(key), follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "https://cdn.example.com/s/720.m3u8" and r.headers["x-quality"] == "720p"


def test_provider_restrictions_are_reported_not_bypassed(client, key, app_state):
    app_state.upstream.media = sample_media(limited=True, limitedCode="GEO")
    r = client.get(f"/api/v1/movie/stream?{Q}", headers=H(key))
    assert r.status_code == 403 and r.json()["error"]["code"] == "media_restricted" and "GEO" in r.json()["error"]["message"]
    app_state.upstream.media = sample_media(hasResource=False, downloads=[], streams=[])
    assert client.get(f"/api/v1/movie/stream?{Q}", headers=H(key)).json()["error"]["code"] == "media_unavailable"
    app_state.upstream.media = sample_media(downloads=[], captions=[], streams=[])
    assert client.get(f"/api/v1/movie/stream?{Q}", headers=H(key)).status_code == 404


def test_upstream_failure_is_refunded_and_reported(client, key, app_state):
    app_state.upstream.fail = UpstreamError(504, "upstream_timeout", "The upstream provider timed out.")
    r = client.get(f"/api/v1/movie/stream?{Q}", headers=H(key))
    assert r.status_code == 504 and r.json()["error"]["code"] == "upstream_timeout" and used(client)["quota"]["used"] == 0
    app_state.upstream.fail = None


def test_stream_and_download_count_toward_quota_and_are_categorised(client, key, app_state, login):
    set_plan(app_state, "alice", "starter")
    client.get(f"/api/v1/search?q=x", headers=H(key)); client.get(f"/api/v1/movie/details?detail_path=a&subject_id={SID}", headers=H(key))
    client.get(f"/api/v1/movie/qualities?{Q}", headers=H(key)); client.get(f"/api/v1/movie/stream?{Q}", headers=H(key))
    client.get(f"/api/v1/movie/stream?{Q}", headers=H(key)); client.get(f"/api/v1/movie/download?{Q}&quality=480p", headers=H(key))
    u = used(client)
    assert u["quota"]["used"] == 6 and u["byCategory"] == {"search": 1, "details": 1, "qualities": 1, "stream": 2, "download": 1}
    login("tok-root")
    a = client.get("/api/admin/analytics", headers=auth("tok-root")).json()["data"]["byCategory"]
    assert a["stream"]["requests"] == 2 and a["download"]["requests"] == 1 and a["search"]["requests"] == 1 and a["stream"]["errors"] == 0


def test_streaming_respects_the_monthly_quota(client, key, app_state):
    app_state.store.update("plans", "free", {"monthlyQuota": 2, "requestsPerMinute": 100})
    assert [client.get(f"/api/v1/movie/stream?{Q}", headers=H(key)).status_code for _ in range(3)] == [200, 200, 429]


# ----------------------------- optional proxy -----------------------------
BODY = bytes(range(256)) * 400            # 102,400 bytes


def upstream_handler(request: httpx.Request):
    if "expired" in request.url.path:
        return httpx.Response(403)
    if request.url.path.endswith("redir.mp4"):
        return httpx.Response(302, headers={"location": "http://127.0.0.1/secret"})
    rng = request.headers.get("range")
    if rng:
        a, _, b = rng.removeprefix("bytes=").partition("-")
        a, b = int(a), (int(b) if b else len(BODY) - 1)
        return httpx.Response(206, content=BODY[a:b + 1], headers={"content-range": f"bytes {a}-{b}/{len(BODY)}", "content-type": "video/mp4", "accept-ranges": "bytes"})
    return httpx.Response(200, content=BODY, headers={"content-type": "video/mp4", "accept-ranges": "bytes"})


@pytest.fixture
def proxy_ready(app_state, key):
    set_plan(app_state, "alice", "business")
    app_state.store.set("settings", "feature_media_proxy", {"enabled": True})
    app_state.proxy_transport = httpx.MockTransport(upstream_handler)
    return key


def test_proxy_is_off_by_default_and_needs_the_plan_entitlement(client, key, app_state):
    set_plan(app_state, "alice", "business")
    r = client.get(f"/api/v1/movie/stream?{Q}&mode=proxy&quality=480p", headers=H(key))
    assert r.status_code == 403 and r.json()["error"]["code"] == "proxy_disabled"
    app_state.store.set("settings", "feature_media_proxy", {"enabled": True})
    set_plan(app_state, "alice", "pro")
    assert client.get(f"/api/v1/movie/stream?{Q}&mode=proxy&quality=480p", headers=H(key)).json()["error"]["code"] == "plan_restricted"


def test_proxy_streams_full_file_and_honours_range_requests(client, proxy_ready):
    k = proxy_ready
    r = client.get(f"/api/v1/movie/stream?{Q}&mode=proxy&quality=480p", headers=H(k))
    assert r.status_code == 200 and r.content == BODY and r.headers["content-type"] == "video/mp4" and "no-store" in r.headers["cache-control"]
    r = client.get(f"/api/v1/movie/stream?{Q}&mode=proxy&quality=480p", headers={**H(k), "Range": "bytes=100-199"})
    assert r.status_code == 206 and r.content == BODY[100:200] and r.headers["content-range"] == f"bytes 100-199/{len(BODY)}"
    r = client.get(f"/api/v1/movie/stream?{Q}&mode=proxy&quality=480p", headers={**H(k), "Range": "bytes=0-1,5-9"})   # multi-range ignored -> full file
    assert r.status_code == 200 and len(r.content) == len(BODY)


def test_proxy_download_sets_attachment_filename_and_meters_bytes(client, proxy_ready, app_state):
    k = proxy_ready
    r = client.get(f"/api/v1/movie/download?{Q}&mode=proxy&quality=480p", headers=H(k))
    assert r.headers["content-disposition"] == 'attachment; filename="Avatar (2009) 480p.mp4"' and r.content == BODY
    time.sleep(0.05)
    assert (app_state.store.get("proxy_usage", __import__("gateway.proxy", fromlist=["x"]).day_key("alice")) or {}).get("bytes") == len(BODY)
    assert used(client)["proxiedBytes"] == len(BODY)


def test_proxy_caps_bandwidth_per_request_and_per_day(client, proxy_ready, app_state):
    k = proxy_ready
    app_state.settings.proxy_max_bytes_per_request = 50_000
    r = client.get(f"/api/v1/movie/stream?{Q}&mode=proxy&quality=480p", headers=H(k))
    assert r.status_code == 413 and r.json()["error"]["code"] == "too_large_for_proxy"
    app_state.settings.proxy_max_bytes_per_request = 10**9
    app_state.settings.proxy_daily_bytes_per_account = 1000
    app_state.store.set("proxy_usage", __import__("gateway.proxy", fromlist=["x"]).day_key("alice"), {"bytes": 1000})
    r = client.get(f"/api/v1/movie/stream?{Q}&mode=proxy&quality=480p", headers=H(k))
    assert r.status_code == 429 and r.json()["error"]["code"] == "proxy_quota_exceeded"


def test_proxy_limits_concurrent_streams_per_account(client, proxy_ready, app_state):
    from gateway import proxy
    assert proxy.acquire_slot(app_state.store, "alice", 1)
    r = client.get(f"/api/v1/movie/stream?{Q}&mode=proxy&quality=480p", headers=H(proxy_ready))
    assert r.status_code == 429 and r.json()["error"]["code"] == "proxy_concurrency_limited"


def test_expired_provider_urls_and_unsafe_redirects_are_handled(client, proxy_ready, app_state):
    app_state.upstream.media = sample_media(downloads=[{"id": "e", "url": "https://cdn.example.com/expired/480.mp4", "resolution": 480, "size": 10}], streams=[])
    r = client.get(f"/api/v1/movie/stream?{Q}&mode=proxy&quality=480p", headers=H(proxy_ready))
    assert r.status_code == 410 and r.json()["error"]["code"] == "source_expired"
    app_state.upstream.media = sample_media(downloads=[{"id": "r", "url": "https://cdn.example.com/redir.mp4", "resolution": 480, "size": 10}], streams=[])
    r = client.get(f"/api/v1/movie/stream?{Q}&mode=proxy&quality=480p", headers=H(proxy_ready))
    assert r.status_code == 502 and r.json()["error"]["code"] == "unsafe_source"
    app_state.upstream.media = sample_media(downloads=[{"id": "p", "url": "http://10.0.0.5/x.mp4", "resolution": 480, "size": 10}], streams=[])
    assert client.get(f"/api/v1/movie/stream?{Q}&quality=480p", headers=H(proxy_ready)).json()["error"]["code"] == "unsafe_source"   # never even handed out


def test_admin_feature_switch_for_the_proxy(client, login):
    login("tok-root")
    assert client.get("/api/admin/features", headers=auth("tok-root")).json()["data"][0]["enabled"] is False
    assert client.put("/api/admin/features/media_proxy", json={"enabled": True}, headers=auth("tok-root")).status_code == 200
    assert client.get("/api/admin/features", headers=auth("tok-root")).json()["data"][0]["enabled"] is True
    assert client.put("/api/admin/features/nope", json={"enabled": True}, headers=auth("tok-root")).status_code == 404
    assert client.put("/api/admin/features/media_proxy", json={"enabled": True}, headers=auth("tok-alice")).status_code == 403

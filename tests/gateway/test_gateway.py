import time

from gateway.plans import DEFAULT_PLANS, seed_plans
from gateway.security import MAC_NOTICE, device_info, generate_api_key, hash_key, mask_ip
from gateway.upstream import UpstreamError

from .conftest import auth


def test_exactly_four_plans_seeded_idempotently(client, app_state):
    seed_plans(app_state.store); seed_plans(app_state.store)
    plans = app_state.store.query("plans")
    assert sorted(p["id"] for p in plans) == ["business", "free", "pro", "starter"] and len(plans) == 4
    assert len(client.get("/api/plans").json()["data"]) == 4


def test_health_ready_and_openapi_scope(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").status_code == 200
    paths = client.get("/openapi.json").json()["paths"]
    assert paths and all(p.startswith("/api/v1/") for p in paths)  # console/admin routes are not published


def test_admin_authorization(client, login):
    login("tok-alice"); login("tok-root"); login("tok-claim")
    assert client.get("/api/admin/users", headers=auth("tok-alice")).status_code == 403
    assert client.get("/api/admin/users").status_code == 401
    assert client.get("/api/admin/users", headers=auth("tok-root")).status_code == 200   # ADMIN_GITHUB_IDS
    assert client.get("/api/admin/users", headers=auth("tok-claim")).status_code == 200  # stored role


def test_key_lifecycle_and_hash_only_storage(client, make_key, app_state):
    k = make_key()
    assert k["key"].startswith("nma_live_") and k["mode"] == "live"
    stored = app_state.store.get("api_keys", k["id"])
    assert stored["hash"] == hash_key(k["key"]) and k["key"] not in str(stored)
    listed = client.get("/api/console/keys", headers=auth("tok-alice")).json()["data"]
    assert "key" not in listed[0] and "hash" not in listed[0]
    r = client.get("/api/v1/trending", headers={"X-API-Key": k["key"]})
    assert r.status_code == 200 and r.json()["success"] is True and "X-Quota-Remaining" in r.headers
    client.post(f"/api/console/keys/{k['id']}/revoke", headers=auth("tok-alice"))
    assert client.get("/api/v1/trending", headers={"X-API-Key": k["key"]}).status_code == 401


def test_key_only_in_header_never_query(client, make_key):
    k = make_key()
    assert client.get(f"/api/v1/trending?api_key={k['key']}").status_code == 401
    assert client.get("/api/v1/trending").status_code == 401
    assert client.get("/api/v1/trending", headers={"X-API-Key": "garbage"}).status_code == 401


def test_expired_key_rejected(client, make_key, app_state):
    k = make_key()
    app_state.store.update("api_keys", k["id"], {"expiresAt": time.time() - 5})
    assert client.get("/api/v1/trending", headers={"X-API-Key": k["key"]}).json()["error"]["code"] == "api_key_expired"


def test_rotate_revokes_old(client, make_key):
    k = make_key()
    new = client.post(f"/api/console/keys/{k['id']}/rotate", headers=auth("tok-alice")).json()["data"]
    assert client.get("/api/v1/trending", headers={"X-API-Key": k["key"]}).status_code == 401
    assert client.get("/api/v1/trending", headers={"X-API-Key": new["key"]}).status_code == 200


def test_cross_user_isolation(client, make_key, login):
    k = make_key("tok-alice"); login("tok-bob")
    for method, url in (("post", f"/api/console/keys/{k['id']}/revoke"), ("post", f"/api/console/keys/{k['id']}/rotate"), ("delete", f"/api/console/keys/{k['id']}")):
        assert getattr(client, method)(url, headers=auth("tok-bob")).status_code == 404
    assert client.get("/api/console/keys", headers=auth("tok-bob")).json()["data"] == []
    assert client.get("/api/v1/trending", headers={"X-API-Key": k["key"]}).status_code == 200  # still valid


def test_quota_shared_across_keys_and_enforced(client, make_key, app_state):
    app_state.store.update("plans", "free", {"monthlyQuota": 2, "requestsPerMinute": 100})
    k1 = make_key(label="a"); k2 = client.post("/api/console/keys", json={"label": "b"}, headers=auth("tok-alice")).json()["data"]
    assert client.get("/api/v1/trending", headers={"X-API-Key": k1["key"]}).status_code == 200
    assert client.get("/api/v1/trending", headers={"X-API-Key": k2["key"]}).status_code == 200
    r = client.get("/api/v1/trending", headers={"X-API-Key": k2["key"]})  # extra keys do not bypass the account quota
    assert r.status_code == 429 and r.json()["error"]["code"] == "quota_exceeded" and "Retry-After" in r.headers


def test_per_minute_rate_limit(client, make_key, app_state):
    app_state.store.update("plans", "free", {"requestsPerMinute": 2, "monthlyQuota": 100})
    k = make_key()
    codes = [client.get("/api/v1/trending", headers={"X-API-Key": k["key"]}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_usage_and_logs_reflect_real_requests(client, make_key):
    k = make_key()
    for _ in range(3):
        client.get("/api/v1/search?q=avatar", headers={"X-API-Key": k["key"]})
    u = client.get("/api/console/usage", headers=auth("tok-alice")).json()["data"]
    assert u["sampledRequests"] == 3 and u["byRoute"]["/api/v1/search"] == 3 and u["quota"]["used"] == 3
    logs = client.get("/api/console/logs", headers=auth("tok-alice")).json()["data"]
    assert len(logs) == 3 and "hash" not in str(logs) and k["key"] not in str(logs)
    assert client.get("/api/console/usage/export.csv", headers=auth("tok-alice")).text.startswith("ts,route")


def test_upstream_failure_is_refunded_and_hides_internals(client, make_key, app_state):
    k = make_key()
    app_state.upstream.fail = UpstreamError(504, "upstream_timeout", "The upstream provider timed out.")
    r = client.get("/api/v1/trending", headers={"X-API-Key": k["key"]})
    assert r.status_code == 504 and r.json()["error"]["code"] == "upstream_timeout" and "Traceback" not in r.text
    assert client.get("/api/console/usage", headers=auth("tok-alice")).json()["data"]["quota"]["used"] == 0


def test_validation_errors_use_envelope(client, make_key):
    k = make_key()
    r = client.get("/api/v1/search", headers={"X-API-Key": k["key"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error" and "requestId" in r.json()["meta"]


def test_admin_plan_assignment_history_audit_and_enforcement(client, login, make_key, app_state):
    k = make_key(); login("tok-root")
    r = client.put("/api/admin/users/alice/plan", json={"planId": "pro", "quotaOverride": 5}, headers=auth("tok-root"))
    assert r.status_code == 200
    d = client.get("/api/admin/users/alice", headers=auth("tok-root")).json()["data"]
    assert d["plan"]["id"] == "pro" and d["quota"]["limit"] == 5 and d["planHistory"][0]["to"] == "pro"
    assert [a["action"] for a in client.get("/api/admin/audit", headers=auth("tok-root")).json()["data"]] == ["user.plan_assigned"]
    assert client.put("/api/admin/users/alice/plan", json={"planId": "gold"}, headers=auth("tok-root")).status_code == 422  # no fifth plan
    assert client.put("/api/admin/plans/gold", json={"name": "x"}, headers=auth("tok-root")).status_code == 404


def test_expired_plan_falls_back_to_free(client, make_key, app_state):
    make_key()
    app_state.store.update("users", "alice", {"planId": "business", "planExpiresAt": time.time() - 10})
    assert client.get("/api/console/me", headers=auth("tok-alice")).json()["data"]["plan"]["id"] == "free"


def test_suspend_blocks_console_and_keys_and_is_audited(client, make_key, login):
    k = make_key(); login("tok-root")
    assert client.post("/api/admin/users/alice/suspend", headers=auth("tok-root")).status_code == 200
    assert client.get("/api/v1/trending", headers={"X-API-Key": k["key"]}).status_code == 403
    assert client.get("/api/console/me", headers=auth("tok-alice")).status_code in (401, 403)  # sessions are deleted on suspension
    client.post("/api/admin/users/alice/reactivate", headers=auth("tok-root"))
    assert client.get("/api/v1/trending", headers={"X-API-Key": k["key"]}).status_code == 200
    assert client.post("/api/admin/users/root/suspend", headers=auth("tok-root")).status_code == 409


def test_plan_edit_by_admin_is_persisted(client, login):
    login("tok-root")
    r = client.put("/api/admin/plans/starter", json={"priceMonthly": 12, "monthlyQuota": 20000}, headers=auth("tok-root"))
    assert r.json()["data"]["priceMonthly"] == 12 and r.json()["data"]["monthlyQuota"] == 20000


def test_account_export_and_delete(client, make_key, app_state):
    k = make_key()
    ex = client.get("/api/console/account/export", headers=auth("tok-alice")).text
    assert k["key"] not in ex and hash_key(k["key"]) not in ex
    assert client.delete("/api/console/account", json={"confirm": "nope"}, headers=auth("tok-alice")).status_code == 422
    assert client.delete("/api/console/account", json={"confirm": "DELETE"}, headers=auth("tok-alice")).status_code == 200
    assert app_state.store.get("users", "alice") is None and app_state.store.count("api_keys") == 0


def test_security_headers_present(client):
    r = client.get("/health")
    assert r.headers["X-Content-Type-Options"] == "nosniff" and "frame-ancestors 'none'" in r.headers["Content-Security-Policy"] and r.headers["X-Request-Id"]


def test_mask_ip_and_device_and_keygen():
    assert mask_ip("192.168.1.45") == "192.168.1.xxx"
    assert mask_ip("2001:db8:85a3:8d3:1319:8a2e:370:7348").endswith("xxxx") and "7348" not in mask_ip("2001:db8:85a3:8d3:1319:8a2e:370:7348")
    assert mask_ip("not-an-ip") == "unknown" and mask_ip(None) == "unknown"
    assert device_info("Mozilla/5.0 (iPad; CPU OS 17) Safari")["deviceCategory"] == "tablet"
    assert device_info("Mozilla/5.0 (Windows NT 10.0) Chrome/120")["deviceCategory"] == "desktop/PC"
    assert device_info("")["deviceCategory"] == "unknown"
    p1, h1, _ = generate_api_key(); p2, _, _ = generate_api_key()
    assert p1 != p2 and h1 == hash_key(p1) and len(h1) == 64


def test_seeding_never_overwrites_admin_edits(app_state):
    app_state.store.update("plans", "pro", {"monthlyQuota": 777})
    seed_plans(app_state.store)
    assert app_state.store.get("plans", "pro")["monthlyQuota"] == 777 and app_state.store.count("plans") == 4


def test_test_and_live_key_modes(client, make_key):
    t = make_key(label="t", mode="test")
    assert t["key"].startswith("nma_test_") and t["mode"] == "test"
    assert client.get("/api/v1/usage", headers={"X-API-Key": t["key"]}).json()["data"]["keyMode"] == "test"
    assert client.post("/api/console/keys", json={"label": "x", "mode": "prod"}, headers=auth("tok-alice")).status_code == 422
    assert client.get("/api/v1/trending", headers={"X-API-Key": "mvk_" + "a" * 43}).status_code == 401  # old prefix not accepted


def test_pepper_changes_stored_hash_and_invalidates_other_peppers(app_state):
    from gateway.security import generate_api_key
    p, h, _ = generate_api_key("live", "pepper-1")
    assert h == hash_key(p, "pepper-1") and h != hash_key(p, "pepper-2") and h != hash_key(p)


def test_files_endpoint_is_a_plan_entitlement(client, make_key, login):
    k = make_key(); login("tok-root")
    q = "/api/v1/titles/files?subject_id=" + "1" * 18 + "&title=x"
    r = client.get(q, headers={"X-API-Key": k["key"]})
    assert r.status_code == 403 and r.json()["error"]["code"] == "plan_restricted"
    assert client.get("/api/console/usage", headers=auth("tok-alice")).json()["data"]["quota"]["used"] == 0  # rejected request is free
    client.put("/api/admin/users/alice/plan", json={"planId": "starter"}, headers=auth("tok-root"))
    assert client.get(q, headers={"X-API-Key": k["key"]}).status_code == 200


def test_validation_rejections_are_not_charged(client, make_key):
    k = make_key()
    for _ in range(3):
        assert client.get("/api/v1/search", headers={"X-API-Key": k["key"]}).status_code == 422
    assert client.get("/api/console/usage", headers=auth("tok-alice")).json()["data"]["quota"]["used"] == 0


def test_revocation_is_immediate_and_logs_never_contain_keys(client, make_key, app_state):
    k = make_key()
    assert client.get("/api/v1/trending", headers={"X-API-Key": k["key"]}).status_code == 200
    client.post(f"/api/console/keys/{k['id']}/revoke", headers=auth("tok-alice"))
    assert client.get("/api/v1/trending", headers={"X-API-Key": k["key"]}).status_code == 401
    dump = str(app_state.store._d)
    assert k["key"] not in dump

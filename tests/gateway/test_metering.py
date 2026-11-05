"""Shared metering: atomic quota, concurrency across 'instances', month rollover, failed-auth throttle, spoof-resistant IPs."""
import threading

from fastapi.testclient import TestClient

from gateway import meter
from gateway.main import create_app
from gateway.security import client_ip
from gateway.store import MemoryStore

from .conftest import auth, make_state

PLAN = {"requestsPerMinute": 1000, "concurrency": 1000, "monthlyQuota": 10}


def test_quota_cannot_be_exceeded_under_parallel_admission():
    s, results = MemoryStore(), []
    def worker(i): results.append(meter.admit(s, "u", PLAN, f"t{i}", 1_700_000_000, 30)["ok"])
    ts = [threading.Thread(target=worker, args=(i,)) for i in range(80)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert sum(results) == 10


def test_quota_resets_on_new_utc_month():
    s = MemoryStore()
    for i in range(10): assert meter.admit(s, "u", PLAN, f"t{i}", 1_700_000_000, 30)["ok"]
    assert not meter.admit(s, "u", PLAN, "x", 1_700_000_000, 30)["ok"]
    assert meter.admit(s, "u", PLAN, "y", 1_700_000_000 + 40 * 86400, 30)["ok"]


def test_concurrency_slots_and_lease_expiry():
    s, p = MemoryStore(), {"requestsPerMinute": 100, "concurrency": 2, "monthlyQuota": 100}
    assert meter.admit(s, "c", p, "a", 100, 30)["ok"] and meter.admit(s, "c", p, "b", 100, 30)["ok"]
    assert meter.admit(s, "c", p, "c", 100, 30)["code"] == "concurrency_limited"
    meter.release(s, "c", "a", 0, 100)
    assert meter.admit(s, "c", p, "d", 100, 30)["ok"]
    assert meter.admit(s, "c", p, "e", 200, 30)["ok"]  # crashed instance: leases expired on their own after 30s


def test_rejections_do_not_consume_quota():
    s, p = MemoryStore(), {"requestsPerMinute": 1, "concurrency": 5, "monthlyQuota": 100}
    assert meter.admit(s, "r", p, "a", 100, 30)["ok"]
    for i in range(5): assert meter.admit(s, "r", p, f"x{i}", 100, 30)["code"] == "rate_limited"
    assert meter.used_this_month(s, "r", 100) == 1


def test_two_app_instances_share_one_quota_and_concurrency_limit():
    store = MemoryStore()
    a, b = TestClient(create_app(make_state(store))), TestClient(create_app(make_state(store)))
    store.update("plans", "free", {"monthlyQuota": 4, "requestsPerMinute": 100})
    key = a.post("/api/console/keys", json={"label": "k"}, headers=auth("tok-alice")).json()["data"]["key"]
    codes = [c.get("/api/v1/trending", headers={"X-API-Key": key}).status_code for c in (a, b, a, b, a, b)]
    assert codes == [200, 200, 200, 200, 429, 429]


def test_failed_key_attempts_are_throttled_across_instances():
    store = MemoryStore()
    a, b = TestClient(create_app(make_state(store))), TestClient(create_app(make_state(store)))
    codes = [(a if i % 2 else b).get("/api/v1/trending", headers={"X-API-Key": "nma_live_" + "x" * 43}).status_code for i in range(35)]
    assert codes[:30] == [401] * 30 and codes[-1] == 429


def test_client_ip_ignores_spoofed_forwarded_for_entries():
    assert client_ip({"x-forwarded-for": "6.6.6.6, 203.0.113.9"}, "10.0.0.1", 1) == "203.0.113.9"
    assert client_ip({"x-forwarded-for": "6.6.6.6, 203.0.113.9"}, "10.0.0.1", 0) == "10.0.0.1"
    assert client_ip({}, "10.0.0.1", 1) == "10.0.0.1"

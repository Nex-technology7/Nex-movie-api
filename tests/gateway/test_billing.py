"""Flutterwave billing with a mocked provider. No network. Covers checkout, verification, webhook, replay, admin and edge cases."""
import json
import time

from fastapi.testclient import TestClient

from gateway.main import create_app
from gateway.store import MemoryStore

from .conftest import WEBHOOK_HASH, auth, make_state, paid


def checkout(client, login, plan="starter", tok="tok-alice", **extra):
    login(tok)
    r = client.post("/api/console/billing/checkout", json={"planId": plan, **extra}, headers=auth(tok))
    return r


def hook(client, ref, id_=1001, status="successful", hash_=WEBHOOK_HASH, event="charge.completed"):
    body = {"event": event, "data": {"id": id_, "tx_ref": ref, "status": status, "amount": 9, "currency": "USD"}}
    return client.post("/api/webhooks/flutterwave", content=json.dumps(body), headers={"verif-hash": hash_, "Content-Type": "application/json"})


def plan_of(client, tok="tok-alice"):
    return client.get("/api/console/me", headers=auth(tok)).json()["data"]["plan"]["id"]


def test_checkout_uses_server_side_price_and_ignores_client_amounts(client, app_state, login):
    r = checkout(client, login, amount=1, currency="NGN", priceMonthly=0)
    assert r.status_code == 201 and r.json()["data"]["link"].startswith("https://checkout.example/")
    ref = r.json()["data"]["txRef"]
    t = app_state.store.get("transactions", ref)
    assert (t["amount"], t["currency"], t["planId"], t["status"], t["granted"]) == (9, "USD", "starter", "pending", False)
    sent = app_state.flw.created[0]
    assert sent["amount"] == 9 and sent["redirect_url"] == "https://api.example.test/billing/return" and sent["customer"]["email"] == "alice@example.com"


def test_checkout_rejects_free_unknown_and_unconfigured(client, login):
    assert checkout(client, login, "free").status_code == 422
    assert checkout(client, login, "gold").status_code == 422
    c2 = TestClient(create_app(make_state(env={})))  # no Flutterwave credentials anywhere
    r = c2.post("/api/console/billing/checkout", json={"planId": "starter"}, headers=auth("tok-alice"))
    assert r.status_code == 503 and r.json()["error"]["code"] == "payments_not_configured"
    assert c2.get("/api/console/billing", headers=auth("tok-alice")).json()["data"]["paymentsConfigured"] is False
    assert c2.get("/api/console/me", headers=auth("tok-alice")).json()["data"]["features"]["payments"] is False
    assert c2.post("/api/webhooks/flutterwave", content="{}", headers={"verif-hash": WEBHOOK_HASH}).status_code == 503


def test_browser_return_grants_nothing(client, login, app_state):
    ref = checkout(client, login).json()["data"]["txRef"]
    r = client.get(f"/billing/return?tx_ref={ref}&status=successful&transaction_id=1001", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/#/billing-result/{ref}/1001"
    assert plan_of(client) == "free" and app_state.store.get("transactions", ref)["status"] == "pending"
    assert client.get("/billing/return?tx_ref=<script>", follow_redirects=False).headers["location"] == "/#/plans"


def test_verify_grants_only_after_provider_confirms(client, login, app_state):
    ref = checkout(client, login).json()["data"]["txRef"]
    v = lambda: client.post("/api/console/billing/verify", json={"txRef": ref}, headers=auth("tok-alice")).json()["data"]
    assert v()["status"] == "pending" and plan_of(client) == "free"       # provider has no record yet
    app_state.flw.resp[ref] = paid(ref, status="pending")
    assert v()["status"] == "pending" and plan_of(client) == "free"
    app_state.flw.resp[ref] = paid(ref)
    assert v()["granted"] is True and plan_of(client) == "starter"
    me = client.get("/api/console/me", headers=auth("tok-alice")).json()["data"]
    assert me["plan"]["entitlements"]["files"] is True
    sub = app_state.store.get("subscriptions", "alice")
    assert sub["status"] == "active" and sub["autoRenew"] is False and abs(sub["currentPeriodEnd"] - (time.time() + 30 * 86400)) < 60
    assert v().get("alreadyProcessed") and app_state.store.count("plan_history", [("uid", "==", "alice")]) == 1


def test_mismatches_are_held_for_review_and_grant_nothing(client, login, app_state):
    for kw in ({"amount": 1}, {"currency": "NGN"}, {"email": "attacker@example.com"}):
        ref = checkout(client, login).json()["data"]["txRef"]
        app_state.flw.resp[ref] = paid(ref, **kw)
        r = client.post("/api/console/billing/verify", json={"txRef": ref}, headers=auth("tok-alice")).json()["data"]
        assert r["status"] == "needs_review", kw
        assert plan_of(client) == "free"
    ref = checkout(client, login).json()["data"]["txRef"]
    app_state.flw.resp[ref] = paid(ref, tx_ref="nma-" + "0" * 24)  # provider record for a different reference
    assert client.post("/api/console/billing/verify", json={"txRef": ref}, headers=auth("tok-alice")).json()["data"]["status"] == "pending"
    assert plan_of(client) == "free"


def test_failed_payment_is_recorded_and_never_grants(client, login, app_state):
    ref = checkout(client, login).json()["data"]["txRef"]
    app_state.flw.resp[ref] = paid(ref, status="failed")
    assert client.post("/api/console/billing/verify", json={"txRef": ref}, headers=auth("tok-alice")).json()["data"]["status"] == "failed"
    assert app_state.store.get("transactions", ref)["status"] == "failed" and plan_of(client) == "free"


def test_users_cannot_verify_other_users_transactions(client, login):
    ref = checkout(client, login).json()["data"]["txRef"]
    login("tok-bob")
    assert client.post("/api/console/billing/verify", json={"txRef": ref}, headers=auth("tok-bob")).status_code == 404
    assert client.post("/api/console/billing/verify", json={"txRef": "bad ref"}, headers=auth("tok-bob")).status_code == 422


def test_webhook_requires_valid_signature(client, login, app_state):
    ref = checkout(client, login).json()["data"]["txRef"]
    app_state.flw.resp[ref] = paid(ref)
    assert hook(client, ref, hash_="wrong").status_code == 401
    assert client.post("/api/webhooks/flutterwave", content="{}").status_code == 401
    assert plan_of(client) == "free"
    assert hook(client, ref).status_code == 200 and plan_of(client) == "starter"


def test_webhook_is_idempotent_and_replay_safe(client, login, app_state):
    ref = checkout(client, login).json()["data"]["txRef"]
    app_state.flw.resp[ref] = paid(ref)
    assert hook(client, ref).json()["data"]["status"] == "successful"
    end = app_state.store.get("users", "alice")["planExpiresAt"]
    for _ in range(3):
        assert hook(client, ref).json()["data"]["status"] == "duplicate"
    assert app_state.store.get("users", "alice")["planExpiresAt"] == end
    assert app_state.store.count("plan_history", [("uid", "==", "alice")]) == 1


def test_forged_webhook_body_cannot_grant_without_provider_confirmation(client, login, app_state):
    ref = checkout(client, login).json()["data"]["txRef"]
    app_state.flw.resp[ref] = paid(ref, status="pending")           # provider says NOT paid; body claims successful
    assert hook(client, ref, status="successful").json()["data"]["status"] == "pending"
    assert plan_of(client) == "free"


def test_webhook_unknown_malformed_and_provider_outage(client, login, app_state):
    assert hook(client, "nma-" + "a" * 24).json()["data"]["status"] == "unknown"
    assert hook(client, "not-ours").json()["data"]["status"] == "ignored"
    bad = client.post("/api/webhooks/flutterwave", content="not json", headers={"verif-hash": WEBHOOK_HASH})
    assert bad.status_code == 400
    ref = checkout(client, login).json()["data"]["txRef"]
    app_state.flw.down = True
    assert hook(client, ref).status_code == 503                      # 5xx makes Flutterwave retry the webhook
    app_state.flw.down = False
    app_state.flw.resp[ref] = paid(ref)
    assert hook(client, ref).status_code == 200 and plan_of(client) == "starter"   # retry after failure succeeds


def test_renewal_extends_current_period(client, login, app_state):
    r1 = checkout(client, login).json()["data"]["txRef"]; app_state.flw.resp[r1] = paid(r1, id_=1); hook(client, r1, id_=1)
    first = app_state.store.get("users", "alice")["planExpiresAt"]
    r2 = checkout(client, login).json()["data"]["txRef"]; app_state.flw.resp[r2] = paid(r2, id_=2); hook(client, r2, id_=2)
    assert abs(app_state.store.get("users", "alice")["planExpiresAt"] - (first + 30 * 86400)) < 1


def test_provider_transaction_id_cannot_pay_twice(client, login, app_state):
    r1 = checkout(client, login).json()["data"]["txRef"]; app_state.flw.resp[r1] = paid(r1, id_=7); hook(client, r1, id_=7)
    r2 = checkout(client, login).json()["data"]["txRef"]; app_state.flw.resp[r2] = paid(r2, id_=7)
    assert client.post("/api/console/billing/verify", json={"txRef": r2}, headers=auth("tok-alice")).json()["data"]["status"] == "needs_review"


def test_expired_paid_plan_reverts_and_manual_plan_blocks_checkout(client, login, app_state):
    r1 = checkout(client, login).json()["data"]["txRef"]; app_state.flw.resp[r1] = paid(r1); hook(client, r1)
    app_state.store.update("users", "alice", {"planExpiresAt": time.time() - 5})
    assert plan_of(client) == "free"
    app_state.store.update("users", "alice", {"planId": "pro", "planSource": "manual", "planExpiresAt": None})
    r = client.post("/api/console/billing/checkout", json={"planId": "starter"}, headers=auth("tok-alice"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "manual_plan_active"
    assert client.post("/api/console/billing/downgrade", headers=auth("tok-alice")).status_code == 409


def test_user_downgrade_to_free(client, login, app_state):
    r1 = checkout(client, login).json()["data"]["txRef"]; app_state.flw.resp[r1] = paid(r1); hook(client, r1)
    assert client.post("/api/console/billing/downgrade", headers=auth("tok-alice")).status_code == 200
    assert plan_of(client) == "free" and app_state.store.get("subscriptions", "alice")["status"] == "cancelled"


def test_billing_history_is_scoped_to_the_caller(client, login):
    checkout(client, login); login("tok-bob")
    assert client.get("/api/console/billing", headers=auth("tok-bob")).json()["data"]["transactions"] == []
    assert len(client.get("/api/console/billing", headers=auth("tok-alice")).json()["data"]["transactions"]) == 1


def test_admin_transactions_reverify_and_refund(client, login, app_state):
    r1 = checkout(client, login).json()["data"]["txRef"]; app_state.flw.resp[r1] = paid(r1, amount=1)
    client.post("/api/console/billing/verify", json={"txRef": r1}, headers=auth("tok-alice"))        # -> needs_review
    login("tok-root")
    assert client.get("/api/admin/transactions", headers=auth("tok-alice")).status_code == 403
    rows = client.get("/api/admin/transactions?status=needs_review", headers=auth("tok-root")).json()["data"]
    assert rows[0]["txRef"] == r1 and rows[0]["email"] == "alice@example.com"
    app_state.flw.resp[r1] = paid(r1)                                                                   # provider corrected / underpaid top-up
    assert client.post(f"/api/admin/transactions/{r1}/reverify", headers=auth("tok-root")).json()["data"]["status"] == "successful"
    assert plan_of(client) == "starter"
    r = client.post(f"/api/admin/transactions/{r1}/record-refund", json={"reason": "refunded in dashboard"}, headers=auth("tok-root"))
    assert r.status_code == 200 and plan_of(client) == "free"
    assert "payment.refund_recorded" in [a["action"] for a in client.get("/api/admin/audit", headers=auth("tok-root")).json()["data"]]


def test_delete_account_keeps_payment_records_without_email(client, login, app_state):
    r1 = checkout(client, login).json()["data"]["txRef"]; app_state.flw.resp[r1] = paid(r1); hook(client, r1)
    assert client.delete("/api/console/account", json={"confirm": "DELETE"}, headers=auth("tok-alice")).status_code == 200
    t = app_state.store.get("transactions", r1)
    assert t["email"] is None and t["uidDeleted"] is True and app_state.store.get("users", "alice") is None

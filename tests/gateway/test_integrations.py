"""Optional integrations: disabled by default, validated before activation, secrets write-only and encrypted."""
import pytest
from fastapi.testclient import TestClient

from gateway.main import create_app

from .conftest import FLW_ENV, WEBHOOK_HASH, auth, make_state

OK = lambda cfg: (True, "ok")  # noqa: E731
BAD = lambda cfg: (False, "Provider rejected the credentials.")  # noqa: E731
UNKNOWN = lambda cfg: (None, "Could not reach the provider.")  # noqa: E731


def admin_client(env=None, testers=None, enable=None, **kw):
    st = make_state(env=env if env is not None else {}, testers=testers, enable=enable, **kw)
    c = TestClient(create_app(st))
    return c, st, auth("tok-root")


def fernet_key():
    pytest.importorskip("cryptography")
    from cryptography.fernet import Fernet
    return Fernet.generate_key().decode()


def get_flw(c, h):
    return next(i for i in c.get("/api/admin/integrations", headers=h).json()["data"]["integrations"] if i["key"] == "flutterwave")


def test_everything_is_disabled_by_default():
    c, st, h = admin_client()
    data = c.get("/api/admin/integrations", headers=h).json()["data"]
    assert [i["key"] for i in data["integrations"]] == ["flutterwave", "email", "redis"]
    assert all(not i["configured"] and not i["enabled"] and not i["active"] for i in data["integrations"])
    assert all("setup" in i and i["setup"] for i in data["integrations"])
    f = c.get("/api/status").json()["data"]["features"]
    assert f["payments"] is False and f["email"] is False and f["redis"] is False
    assert st.meter.name == "database"                                      # safe single-instance/DB fallback


def test_admin_only(client):
    assert client.get("/api/admin/integrations", headers=auth("tok-alice")).status_code == 403
    assert client.get("/api/admin/integrations").status_code in (401, 403)


def test_valid_env_credentials_only_mark_configured_never_enabled():
    c, st, h = admin_client(env=dict(FLW_ENV), testers={"flutterwave": OK})
    f = get_flw(c, h)
    assert f["configured"] is True and f["enabled"] is False and f["active"] is False
    assert all(x["source"] == "env" for x in f["fields"] if x["set"])
    blob = str(c.get("/api/admin/integrations", headers=h).json())
    assert "sk-test-not-real" not in blob and WEBHOOK_HASH not in blob
    assert c.get("/api/status").json()["data"]["features"]["payments"] is False
    assert c.post("/api/console/billing/checkout", json={"planId": "starter"}, headers=auth("tok-alice")).status_code == 503
    assert c.post("/api/webhooks/flutterwave", content="{}", headers={"verif-hash": WEBHOOK_HASH}).status_code == 503
    st.integrations.validate_env_in_background()                      # the startup task records a result but must not enable anything
    assert get_flw(c, h)["enabled"] is False and get_flw(c, h)["lastTest"]["ok"] is True


def test_only_an_explicit_validated_admin_enable_activates_it():
    c, st, h = admin_client(env=dict(FLW_ENV), testers={"flutterwave": OK})
    r = c.post("/api/admin/integrations/flutterwave/enable", json={"enabled": True}, headers=h)
    assert r.status_code == 200 and r.json()["data"]["enabled"] is True and r.json()["data"]["active"] is True
    assert c.get("/api/status").json()["data"]["features"]["payments"] is True
    assert c.post("/api/admin/integrations/flutterwave/enable", json={"enabled": False}, headers=h).json()["data"]["active"] is False


def test_enable_is_refused_when_env_credentials_are_invalid():
    c, st, h = admin_client(env=dict(FLW_ENV), testers={"flutterwave": BAD})
    r = c.post("/api/admin/integrations/flutterwave/enable", json={"enabled": True}, headers=h)
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_failed"
    f = get_flw(c, h)
    assert f["configured"] and not f["enabled"] and not f["active"]


def test_changing_credentials_after_enable_deactivates_until_revalidated():
    c, st, h = admin_client(env=dict(FLW_ENV), testers={"flutterwave": OK})
    c.post("/api/admin/integrations/flutterwave/enable", json={"enabled": True}, headers=h)
    assert get_flw(c, h)["active"] is True
    st.integrations.env["FLW_SECRET_KEY"] = "sk-rotated-not-validated"   # operator edits the environment
    st.integrations._invalidate("flutterwave")
    f = get_flw(c, h)
    assert f["configured"] is True and f["enabled"] is False and f["active"] is False
    c.post("/api/admin/integrations/flutterwave/enable", json={"enabled": True}, headers=h)
    assert get_flw(c, h)["active"] is True


def test_missing_optional_credentials_never_block_startup_or_status():
    c, st, h = admin_client(env={})
    assert c.get("/health").status_code == 200 and c.get("/").status_code == 200
    assert all(not i["configured"] and not i["enabled"] and not i["active"] for i in c.get("/api/admin/integrations", headers=h).json()["data"]["integrations"])


def test_payment_ui_and_checkout_are_unavailable_when_disabled():
    c, st, h = admin_client(env={})
    c.get("/api/console/me", headers=h)
    me = c.get("/api/console/me", headers=auth("tok-alice")).json()["data"]
    assert me["features"]["payments"] is False
    r = c.post("/api/console/billing/checkout", json={"planId": "starter"}, headers=auth("tok-alice"))
    assert r.status_code == 503 and r.json()["error"]["code"] == "payments_not_configured"
    assert c.get("/api/console/billing", headers=auth("tok-alice")).json()["data"]["paymentsConfigured"] is False


def test_cannot_enable_when_not_configured_and_error_explains_setup():
    c, st, h = admin_client()
    r = c.post("/api/admin/integrations/flutterwave/enable", json={"enabled": True}, headers=h)
    assert r.status_code == 409 and "FLW_SECRET_KEY" in r.json()["error"]["message"] and "Flutterwave" in r.json()["error"]["message"]
    assert get_flw(c, h)["active"] is False


def test_saving_secrets_requires_an_encryption_key():
    c, st, h = admin_client()
    r = c.put("/api/admin/integrations/flutterwave", json={"values": {"FLW_SECRET_KEY": "sk-xyz", "FLW_SECRET_HASH": "h" * 20}}, headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "encryption_unavailable"


def test_admin_saved_credentials_are_encrypted_validated_then_enabled():
    c, st, h = admin_client(testers={"flutterwave": OK}, settings_encryption_key=fernet_key())
    r = c.put("/api/admin/integrations/flutterwave", json={"values": {"FLW_SECRET_KEY": "sk-live-SECRET123", "FLW_SECRET_HASH": "h" * 20}}, headers=h)
    assert r.status_code == 200 and "sk-live-SECRET123" not in r.text
    raw = st.store.get("settings", "integration_flutterwave")
    assert "sk-live-SECRET123" not in str(raw) and raw["values"]["FLW_SECRET_KEY"] != "sk-live-SECRET123" and raw["enabled"] is False  # ciphertext, off until validated
    f = get_flw(c, h)
    assert f["configured"] and not f["enabled"] and not f["active"]
    assert all(x["value"] is None for x in f["fields"] if x["secret"])
    assert c.post("/api/admin/integrations/flutterwave/enable", json={"enabled": True}, headers=h).json()["data"]["active"] is True
    assert st.integrations.config("flutterwave")["FLW_SECRET_KEY"] == "sk-live-SECRET123"                       # decrypts for server use only
    assert c.post("/api/admin/integrations/flutterwave/enable", json={"enabled": False}, headers=h).json()["data"]["active"] is False


@pytest.mark.parametrize("tester,status", [(BAD, 422), (UNKNOWN, 502)])
def test_invalid_or_unverifiable_credentials_never_activate(tester, status):
    c, st, h = admin_client(testers={"flutterwave": tester}, settings_encryption_key=fernet_key())
    c.put("/api/admin/integrations/flutterwave", json={"values": {"FLW_SECRET_KEY": "sk-bad", "FLW_SECRET_HASH": "h" * 20}}, headers=h)
    r = c.post("/api/admin/integrations/flutterwave/enable", json={"enabled": True}, headers=h)
    assert r.status_code == status and r.json()["error"]["code"] == "validation_failed" and get_flw(c, h)["active"] is False


def test_changing_credentials_switches_the_integration_off_again():
    c, st, h = admin_client(testers={"flutterwave": OK}, settings_encryption_key=fernet_key())
    c.put("/api/admin/integrations/flutterwave", json={"values": {"FLW_SECRET_KEY": "sk-a", "FLW_SECRET_HASH": "h" * 20}}, headers=h)
    c.post("/api/admin/integrations/flutterwave/enable", json={"enabled": True}, headers=h)
    assert get_flw(c, h)["active"]
    c.put("/api/admin/integrations/flutterwave", json={"values": {"FLW_SECRET_KEY": "sk-b"}}, headers=h)
    assert get_flw(c, h)["active"] is False and get_flw(c, h)["configured"] is True


def test_blank_values_keep_saved_secrets_and_clear_removes_them():
    c, st, h = admin_client(testers={"flutterwave": OK}, settings_encryption_key=fernet_key())
    c.put("/api/admin/integrations/flutterwave", json={"values": {"FLW_SECRET_KEY": "sk-a", "FLW_SECRET_HASH": "h" * 20}}, headers=h)
    c.put("/api/admin/integrations/flutterwave", json={"values": {"FLW_SECRET_KEY": ""}}, headers=h)      # UI cannot resend secrets: blank = unchanged
    assert get_flw(c, h)["configured"] is True
    c.put("/api/admin/integrations/flutterwave", json={"values": {}, "clear": ["FLW_SECRET_KEY"]}, headers=h)
    assert get_flw(c, h)["configured"] is False


def test_test_connection_endpoint_reports_clear_errors():
    c, st, h = admin_client(env=dict(FLW_ENV), testers={"flutterwave": BAD})
    r = c.post("/api/admin/integrations/flutterwave/test", headers=h).json()["data"]
    assert r["ok"] is False and "rejected" in r["message"]
    c2, _, h2 = admin_client()
    r = c2.post("/api/admin/integrations/redis/test", headers=h2).json()["data"]
    assert r["ok"] is False and "REDIS_URL" in r["message"]
    assert c2.post("/api/admin/integrations/nope/test", headers=h2).status_code == 404


def test_tester_crash_cannot_take_the_app_down():
    def boom(cfg): raise RuntimeError("kaboom")
    c, st, h = admin_client(env=dict(FLW_ENV), testers={"flutterwave": boom})
    r = c.post("/api/admin/integrations/flutterwave/test", headers=h)
    assert r.status_code == 200 and r.json()["data"]["ok"] is None and "kaboom" not in r.text


def test_email_is_off_by_default_and_test_email_needs_active_integration():
    c, st, h = admin_client()
    assert c.post("/api/admin/integrations/email/send-test", headers=h).status_code == 409
    c2, st2, h2 = admin_client(env={"RESEND_API_KEY": "re_x", "EMAIL_FROM": "Nex <a@b.co>"}, testers={"email": OK}, enable=["email"])
    assert c2.post("/api/admin/integrations/email/send-test", headers=h2).status_code == 200 and st2.mailer.sent[0][0] == "root@example.com"


def test_payment_receipt_email_only_when_email_integration_is_active():
    from .conftest import paid
    c, st, h = admin_client(env={**FLW_ENV, "RESEND_API_KEY": "re_x", "EMAIL_FROM": "Nex <a@b.co>"}, enable=["flutterwave", "email"])
    ref = c.post("/api/console/billing/checkout", json={"planId": "starter"}, headers=auth("tok-alice")).json()["data"]["txRef"]
    st.flw_override.resp[ref] = paid(ref)
    assert c.post("/api/console/billing/verify", json={"txRef": ref}, headers=auth("tok-alice")).json()["data"]["granted"] is True
    assert st.mailer.sent and st.mailer.sent[0][0] == "alice@example.com" and ref in st.mailer.sent[0][2]


def test_redis_falls_back_to_database_meter_when_unavailable(monkeypatch):
    c, st, h = admin_client(env={"REDIS_URL": "redis://localhost:1"}, testers={"redis": OK}, enable=["redis"])
    import gateway.meter as m
    def boom(url): raise RuntimeError("redis down")
    monkeypatch.setattr(m, "RedisMeter", boom)
    assert st.integrations.active("redis") and st.meter.name == "database"
    k = c.post("/api/console/keys", json={"label": "k"}, headers=auth("tok-alice")).json()["data"]["key"]
    assert c.get("/api/v1/trending", headers={"X-API-Key": k}).status_code == 200      # API keeps working


def test_role_management_and_env_admins_are_protected():
    c, st, h = admin_client()
    auth("tok-alice"); auth("tok-claim")
    assert c.post("/api/admin/users/alice/role", json={"role": "admin"}, headers=h).status_code == 200
    assert c.get("/api/admin/users", headers=auth("tok-alice")).status_code == 200
    assert c.post("/api/admin/users/alice/role", json={"role": "user"}, headers=h).status_code == 200
    assert c.get("/api/admin/users", headers=auth("tok-alice")).status_code == 403
    assert c.post("/api/admin/users/root/role", json={"role": "user"}, headers=auth("tok-claim")).status_code == 409   # configured in env
    assert c.post("/api/admin/users/root/role", json={"role": "bogus"}, headers=h).status_code == 422

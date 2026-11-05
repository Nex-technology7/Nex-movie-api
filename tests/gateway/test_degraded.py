"""Startup and hosting with NOTHING configured: no database, no GitHub app, no optional integration."""
import pytest
from fastapi.testclient import TestClient

from gateway.config import Settings
from gateway.main import create_app

ENV_VARS = ["DATABASE_URL", "SQLITE_PATH", "STORE_BACKEND", "GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET", "PUBLIC_BASE_URL", "RENDER_EXTERNAL_URL", "ADMIN_GITHUB_IDS",
            "ADMIN_GITHUB_LOGINS", "FLW_SECRET_KEY", "FLW_SECRET_HASH", "RESEND_API_KEY", "EMAIL_FROM", "REDIS_URL", "KEY_HASH_PEPPER", "SETTINGS_ENCRYPTION_KEY", "APP_ENV", "ALLOWED_ORIGINS"]


@pytest.fixture
def bare(monkeypatch):
    for v in ENV_VARS:
        monkeypatch.delenv(v, raising=False)


def test_settings_construct_with_empty_environment(bare):
    s = Settings()
    assert not s.database_configured and not s.github_configured and s.admin_github_ids == [] and s.public_base_url == ""


def test_app_starts_and_public_site_works_with_nothing_configured(bare):
    with TestClient(create_app()) as c:  # runs the real lifespan
        assert c.get("/health").json() == {"status": "ok"}
        r = c.get("/ready")
        assert r.status_code == 200 and r.json()["status"] == "setup-required" and r.json()["database"] == "not configured"
        assert c.get("/").status_code == 200 and "Nex Movie API" in c.get("/").text
        assert c.get("/app.js").status_code == 200 and c.get("/styles.css").status_code == 200
        spec = c.get("/openapi.json").json()
        assert spec["paths"] and all(p.startswith("/api/v1/") for p in spec["paths"])
        st = c.get("/api/status").json()["data"]
        assert st["features"] == {"database": False, "signIn": False, "payments": False, "email": False, "emailAuth": False, "redis": False} and "DATABASE_URL" in st["setup"]
        plans = c.get("/api/plans").json()["data"]
        assert [p["id"] for p in plans] == ["free", "starter", "pro", "business"]


def test_features_that_need_config_say_so_instead_of_crashing(bare):
    with TestClient(create_app()) as c:
        for path in ("/api/console/me", "/api/console/keys", "/api/admin/users", "/api/admin/integrations"):
            r = c.get(path)
            assert r.status_code == 503 and r.json()["error"]["code"] == "database_not_configured", path
        r = c.get("/api/v1/trending", headers={"X-API-Key": "nma_live_" + "x" * 43})
        assert r.status_code == 503 and r.json()["error"]["code"] == "database_not_configured"
        assert c.get("/auth/github/login", follow_redirects=False).headers["location"].startswith("/#/signin?error=")
        assert c.post("/api/webhooks/flutterwave", content="{}").status_code == 503
        assert c.get("/billing/return?tx_ref=nope", follow_redirects=False).status_code == 303


def test_security_headers_present_even_unconfigured(bare):
    with TestClient(create_app()) as c:
        r = c.get("/")
        assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"] and "firebase" not in r.headers["Content-Security-Policy"].lower()
        assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_sqlite_only_configuration_is_fully_functional(bare, monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "app.db"))
    with TestClient(create_app()) as c:
        r = c.get("/ready").json()
        assert r["status"] == "ready" and r["database"] == "connected" and r["signIn"] is False  # DB but no GitHub app yet
        assert c.get("/api/console/me").status_code == 401                                      # DB works, nobody signed in
        assert [p["id"] for p in c.get("/api/plans").json()["data"]] == ["free", "starter", "pro", "business"]


def test_unreachable_database_degrades_instead_of_crashing(bare, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody:nothing@127.0.0.1:1/none")
    with TestClient(create_app()) as c:
        assert c.get("/health").status_code == 200 and c.get("/").status_code == 200
        r = c.get("/ready")
        assert r.status_code == 503 and r.json()["database"] == "unreachable"
        assert "nobody" not in r.text and "nothing" not in r.text                                 # credentials never leak
        assert c.get("/api/console/me").status_code == 503


def test_memory_store_is_refused_in_production(bare, monkeypatch):
    monkeypatch.setenv("STORE_BACKEND", "memory"); monkeypatch.setenv("APP_ENV", "production")
    with TestClient(create_app()) as c:
        assert c.get("/health").status_code == 200 and c.get("/ready").json()["database"] == "unreachable"

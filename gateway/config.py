"""Environment-driven settings. EVERYTHING is optional at process level: a missing value never stops the app from starting.
Missing values only disable the feature that needs them (and the UI says so). No fake credentials, no insecure fallback secrets."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _list(name: str) -> list[str]:
    return [v.strip() for v in os.getenv(name, "").split(",") if v.strip()]


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    # ---- core (needed for sign-in/dashboard; the public site works without any of them) ----
    env: str = field(default_factory=lambda: os.getenv("APP_ENV", "development"))
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", ""))
    sqlite_path: str = field(default_factory=lambda: os.getenv("SQLITE_PATH", ""))
    store_backend: str = field(default_factory=lambda: os.getenv("STORE_BACKEND", ""))  # "" = auto; "memory" = tests only
    github_client_id: str = field(default_factory=lambda: os.getenv("GITHUB_CLIENT_ID", ""))
    github_client_secret: str = field(default_factory=lambda: os.getenv("GITHUB_CLIENT_SECRET", ""))
    admin_github_ids: list[str] = field(default_factory=lambda: _list("ADMIN_GITHUB_IDS"))
    admin_github_logins: list[str] = field(default_factory=lambda: [x.lower() for x in _list("ADMIN_GITHUB_LOGINS")])
    _public_base_url: str = field(default_factory=lambda: os.getenv("PUBLIC_BASE_URL", "") or os.getenv("RENDER_EXTERNAL_URL", ""))
    # ---- hardening knobs with safe defaults ----
    allowed_origins: list[str] = field(default_factory=lambda: _list("ALLOWED_ORIGINS"))
    trusted_proxy_hops: int = field(default_factory=lambda: _int("TRUSTED_PROXY_HOPS", 1))
    upstream_timeout: float = field(default_factory=lambda: _float("UPSTREAM_TIMEOUT_SECONDS", 20))
    log_retention_days: int = field(default_factory=lambda: _int("LOG_RETENTION_DAYS", 30))
    max_body_bytes: int = field(default_factory=lambda: _int("MAX_BODY_BYTES", 65536))
    session_days: int = field(default_factory=lambda: _int("SESSION_DAYS", 7))
    session_idle_hours: int = field(default_factory=lambda: _int("SESSION_IDLE_HOURS", 24))
    admin_bootstrap_emails: list[str] = field(default_factory=lambda: [x.lower() for x in _list("ADMIN_BOOTSTRAP_EMAIL")])
    proxy_max_bytes_per_request: int = field(default_factory=lambda: _int("PROXY_MAX_BYTES_PER_REQUEST", 4 * 1024**3))
    proxy_daily_bytes_per_account: int = field(default_factory=lambda: _int("PROXY_DAILY_BYTES_PER_ACCOUNT", 10 * 1024**3))
    proxy_concurrent_per_account: int = field(default_factory=lambda: _int("PROXY_CONCURRENT_PER_ACCOUNT", 1))
    media_cache_seconds: int = field(default_factory=lambda: _int("MEDIA_CACHE_SECONDS", 120))
    password_min_length: int = field(default_factory=lambda: _int("PASSWORD_MIN_LENGTH", 10))
    key_hash_pepper: str = field(default_factory=lambda: os.getenv("KEY_HASH_PEPPER", ""))
    settings_encryption_key: str = field(default_factory=lambda: os.getenv("SETTINGS_ENCRYPTION_KEY", ""))

    @property
    def public_base_url(self) -> str:
        return self._public_base_url.rstrip("/")

    @property
    def production(self) -> bool:
        return self.env == "production"

    @property
    def secure_cookies(self) -> bool:
        return self.public_base_url.startswith("https://") or self.production

    @property
    def github_configured(self) -> bool:
        return bool(self.github_client_id and self.github_client_secret and self.public_base_url)

    @property
    def database_configured(self) -> bool:
        return bool(self.database_url or self.sqlite_path or self.store_backend == "memory")


# Optional-integration environment variables. Each integration reads these ONLY if present; absent = integration disabled.
INTEGRATION_ENV = {
    "flutterwave": {"FLW_SECRET_KEY": True, "FLW_SECRET_HASH": True, "FLW_PUBLIC_KEY": False, "FLW_PAYMENT_OPTIONS": False, "FLW_BASE_URL": False},
    "email": {"RESEND_API_KEY": True, "EMAIL_FROM": False},
    "redis": {"REDIS_URL": True},
}  # name -> is_secret

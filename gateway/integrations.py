"""Optional integrations (Flutterwave, Email/Resend, Redis). ALL are disabled by default and never required for startup or hosting.

Lifecycle:  not configured  ->  configured (credentials present: env or admin-saved)  ->  ENABLED (only by an explicit admin action that
passes validation)  ->  active.   Credentials alone NEVER enable an integration, not even valid ones from environment variables.

An integration is ACTIVE only when ALL hold:
  * every required value is present,
  * an admin explicitly enabled it (the enable action runs a live validation and refuses on failure),
  * the credentials are still exactly the ones that were validated (a fingerprint is stored at enable time; changing an env value or a
    saved value deactivates the integration until it is re-validated and re-enabled),
  * its latest connectivity test has not proven the credentials invalid.
Secrets are write-only: no endpoint ever returns them."""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from typing import Callable

import httpx

from .config import INTEGRATION_ENV
from .core import ApiError

CACHE_TTL = 15.0
SPECS = {
    "flutterwave": {"label": "Flutterwave payments", "required": ["FLW_SECRET_KEY", "FLW_SECRET_HASH"],
                    "description": "Online checkout for paid plans (hosted checkout, server-side verification, signed webhook).",
                    "setup": "Create a Flutterwave account, copy the SECRET key (Dashboard > Settings > API Keys; use the test key first) and choose a long random 'secret hash' under Settings > Webhooks. Webhook URL: {base}/api/webhooks/flutterwave. See docs/platform/FLUTTERWAVE_SETUP.md."},
    "email": {"label": "Email (Resend)", "required": ["RESEND_API_KEY", "EMAIL_FROM"],
              "description": "Payment receipts and admin test messages. Nothing else is emailed.",
              "setup": "Create a Resend API key, verify a sending domain, and set EMAIL_FROM to an address on it (e.g. 'Nex Movie API <billing@yourdomain.com>')."},
    "redis": {"label": "Redis (distributed rate limiting)", "required": ["REDIS_URL"],
              "description": "Faster shared rate limiting, concurrency and quota counters. Without it the database is used (still correct, slightly slower).",
              "setup": "Provision Redis (e.g. Render Key Value) and set REDIS_URL (redis:// or rediss://). Switching meters does not migrate in-month counters."},
}


def _crypto(key: str):
    if not key:
        return None
    try:
        from cryptography.fernet import Fernet
        return Fernet(key.encode())
    except Exception:  # missing library or malformed key: saving secrets is simply unavailable
        return None


class IntegrationManager:
    def __init__(self, settings, get_store: Callable, env=None, testers: dict | None = None):
        self.settings, self._store, self.env = settings, get_store, env if env is not None else os.environ
        self.testers = {**DEFAULT_TESTERS, **(testers or {})}
        self._cache: dict[str, tuple[float, dict]] = {}
        self._lock = threading.Lock()
        self._fernet = _crypto(settings.settings_encryption_key)

    # ---- resolution ----
    def _doc(self, key: str) -> dict:
        now = time.time()
        with self._lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < CACHE_TTL:
                return hit[1]
        store = self._store()
        doc = (store.get("settings", f"integration_{key}") if store else None) or {}
        with self._lock:
            self._cache[key] = (now, doc)
        return doc

    def _invalidate(self, key: str):
        with self._lock:
            self._cache.pop(key, None)

    def _need_store(self):
        store = self._store()
        if store is None:
            raise ApiError(503, "database_not_configured", "No database is configured, so integration settings cannot be saved yet.")
        return store

    def values(self, key: str) -> dict:
        """name -> (value, source). Environment wins; otherwise the admin-saved (decrypted) value."""
        out, saved = {}, self._doc(key).get("values", {})
        for name, secret in INTEGRATION_ENV[key].items():
            v = (self.env.get(name) or "").strip()
            if v:
                out[name] = (v, "env")
            elif name in saved:
                try:
                    out[name] = ((self._fernet.decrypt(saved[name].encode()).decode() if secret else saved[name]), "admin")
                except Exception:
                    pass  # undecryptable (key rotated): treated as not set
        return out

    def config(self, key: str) -> dict:
        return {k: v for k, (v, _) in self.values(key).items()}

    def _fingerprint(self, key: str) -> str:
        """Hash of the exact credential set in use. Stored when an admin enables the integration; never reversible, never returned."""
        blob = json.dumps(sorted(self.config(key).items()), separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()

    # ---- state ----
    def configured(self, key: str) -> bool:
        """Credentials present. This says NOTHING about whether the integration is on."""
        have = self.values(key)
        return all(r in have for r in SPECS[key]["required"])

    def enabled(self, key: str) -> bool:
        """True only after an explicit admin enable (which validated the credentials) and only while those credentials are unchanged.
        Default is ALWAYS False, whatever environment variables are present."""
        if not self.configured(key):
            return False
        doc = self._doc(key)
        return doc.get("enabled") is True and doc.get("credsHash") == self._fingerprint(key)

    def active(self, key: str) -> bool:
        return self.enabled(key) and (self._doc(key).get("lastTest") or {}).get("ok") is not False

    # ---- admin operations ----
    def status(self) -> list[dict]:
        out = []
        for key, spec in SPECS.items():
            have, doc = self.values(key), self._doc(key)
            fields = []
            for name, secret in INTEGRATION_ENV[key].items():
                fields.append({"name": name, "secret": secret, "required": name in spec["required"], "set": name in have, "source": have[name][1] if name in have else None,
                               "value": None if secret or name not in have else have[name][0]})
            out.append({"key": key, "label": spec["label"], "description": spec["description"], "fields": fields, "configured": self.configured(key),
                        "enabled": self.enabled(key), "active": self.active(key), "lastTest": doc.get("lastTest"),
                        "setup": spec["setup"].replace("{base}", self.settings.public_base_url or "https://YOUR-HOST"), "canSaveSecrets": self._fernet is not None})
        return out

    def save(self, key: str, values: dict, clear: list[str], actor: str):
        names = INTEGRATION_ENV[key]
        if set(values) - set(names) or set(clear) - set(names):
            raise ApiError(422, "unknown_field", f"Allowed fields: {sorted(names)}")
        store = self._need_store()
        doc = dict(self._doc(key))
        saved = dict(doc.get("values", {}))
        for name, raw in values.items():
            v = (raw or "").strip()
            if not v:
                continue  # empty = leave unchanged (secrets are never echoed back, so the UI cannot resend them)
            if len(v) > 2000 or any(c.isspace() for c in v if name not in ("EMAIL_FROM", "FLW_PAYMENT_OPTIONS")):
                raise ApiError(422, "invalid_value", f"{name} has an invalid format.")
            if names[name]:
                if not self._fernet:
                    raise ApiError(409, "encryption_unavailable", "Saving secrets in the admin UI needs SETTINGS_ENCRYPTION_KEY. Set the secret as an environment variable instead, or generate a key: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\"")
                saved[name] = self._fernet.encrypt(v.encode()).decode()
            else:
                saved[name] = v
        for name in clear:
            saved.pop(name, None)
        # any credential change switches the integration OFF until it is re-validated and explicitly re-enabled
        store.set("settings", f"integration_{key}", {"enabled": False, "credsHash": None, "values": saved, "updatedAt": time.time(), "updatedBy": actor, "lastTest": None})
        self._invalidate(key)

    def test(self, key: str) -> dict:
        if not self.configured(key):
            missing = [r for r in SPECS[key]["required"] if r not in self.values(key)]
            return {"ok": False, "message": f"Not configured. Missing: {', '.join(missing)}. {SPECS[key]['setup'].replace('{base}', self.settings.public_base_url or 'https://YOUR-HOST')}", "at": time.time()}
        try:
            ok, msg = self.testers[key](self.config(key))
        except Exception as e:  # a tester must never take the app down
            ok, msg = None, f"Test could not complete: {type(e).__name__}"
        res = {"ok": ok, "message": msg, "at": time.time()}
        store = self._store()
        if store is not None:
            doc = dict(self._doc(key))
            doc["lastTest"] = res
            store.set("settings", f"integration_{key}", doc)
            self._invalidate(key)
        return res

    def set_enabled(self, key: str, flag: bool, actor: str) -> dict:
        """The ONLY way an integration becomes enabled. Enabling re-validates live and refuses unless the provider accepts the credentials."""
        store = self._need_store()
        doc = dict(self._doc(key))
        if flag:
            if not self.configured(key):
                raise ApiError(409, "integration_not_configured", self.test(key)["message"])
            res = self.test(key)
            if res["ok"] is not True:  # invalid OR unverifiable: never activate on a guess
                raise ApiError(422 if res["ok"] is False else 502, "validation_failed", res["message"])
            doc = dict(self._doc(key))  # re-read: test() stored lastTest
            doc.update({"enabled": True, "credsHash": self._fingerprint(key)})
        else:
            doc.update({"enabled": False, "credsHash": None})
        doc.update({"updatedAt": time.time(), "updatedBy": actor})
        store.set("settings", f"integration_{key}", doc)
        self._invalidate(key)
        return self.status_one(key)

    def status_one(self, key: str) -> dict:
        return next(s for s in self.status() if s["key"] == key)

    def validate_env_in_background(self):
        """At startup: record a connectivity result for configured integrations so admins can see whether credentials work.
        This NEVER enables anything and never raises; a missing database or credential is simply skipped."""
        for key in SPECS:
            try:
                if self.configured(key) and self._store() is not None and self._doc(key).get("lastTest") is None:
                    self.test(key)
            except Exception:
                pass


# ---- connectivity testers: return (True|False|None, message). None = could not determine (network); never activates ----
def test_flutterwave(cfg: dict):
    if len(cfg.get("FLW_SECRET_HASH", "")) < 16:
        return False, "FLW_SECRET_HASH must be a long random value (16+ characters) matching the secret hash in your Flutterwave webhook settings."
    base = (cfg.get("FLW_BASE_URL") or "https://api.flutterwave.com/v3").rstrip("/")
    try:
        r = httpx.get(f"{base}/banks/NG", headers={"Authorization": f"Bearer {cfg['FLW_SECRET_KEY']}"}, timeout=10)
    except httpx.HTTPError:
        return None, "Could not reach Flutterwave to validate the key (network error)."
    if r.status_code == 200:
        return True, "Flutterwave accepted the secret key."
    if r.status_code in (401, 403):
        return False, "Flutterwave rejected the secret key. Check you copied the SECRET key (not the public key) and the right environment (test vs live)."
    return None, f"Unexpected response from Flutterwave (HTTP {r.status_code})."


def test_email(cfg: dict):
    if "@" not in cfg.get("EMAIL_FROM", ""):
        return False, "EMAIL_FROM must contain an email address, e.g. 'Nex <billing@yourdomain.com>'."
    try:
        r = httpx.get("https://api.resend.com/domains", headers={"Authorization": f"Bearer {cfg['RESEND_API_KEY']}"}, timeout=10)
    except httpx.HTTPError:
        return None, "Could not reach Resend (network error)."
    if r.status_code == 200:
        return True, "Resend accepted the API key."
    if r.status_code == 401 and "restricted" in r.text.lower():
        return True, "Resend accepted the key (sending-only access). Use 'Send test email' to confirm your domain."
    if r.status_code in (400, 401, 403):
        return False, "Resend rejected the API key."
    return None, f"Unexpected response from Resend (HTTP {r.status_code})."


def test_redis(cfg: dict):
    try:
        import redis
    except ImportError:
        return False, "The redis Python package is not installed in this deployment."
    try:
        redis.Redis.from_url(cfg["REDIS_URL"], socket_timeout=3, socket_connect_timeout=3).ping()
        return True, "Redis responded to PING."
    except redis.AuthenticationError:
        return False, "Redis rejected the credentials in REDIS_URL."
    except (redis.RedisError, ValueError, OSError):
        return None, "Could not connect to Redis. Check the URL, network access and TLS (rediss://)."


DEFAULT_TESTERS = {"flutterwave": test_flutterwave, "email": test_email, "redis": test_redis}

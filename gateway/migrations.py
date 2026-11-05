"""Idempotent data migrations, run automatically after the database connects (and via scripts/migrate.py). Safe to run repeatedly.

v2: (a) users created by 1.x only ever stored a GitHub-VERIFIED email, so they are marked emailVerified=True; users without an email are False.
    (b) unique-email index documents (`emails/<lowercase>`) are created for verified users where free.
    (c) plans gain the stream/download/proxy entitlements and maxResolution (done by seed_plans without touching admin edits).
    (d) schema version recorded in settings/schema."""
from __future__ import annotations

import logging

from .plans import seed_plans

log = logging.getLogger("gateway.migrate")
SCHEMA_VERSION = 2


def run_migrations(store) -> dict:
    cur = (store.get("settings", "schema") or {}).get("version", 1)
    stats = {"from": cur, "to": SCHEMA_VERSION, "usersUpdated": 0, "emailIndexCreated": 0, "plansTouched": 0}
    stats["plansTouched"] = seed_plans(store)
    if cur >= SCHEMA_VERSION:
        return stats
    offset = 0
    while True:
        rows = store.query("users", order_by="createdAt", limit=200, offset=offset)
        if not rows:
            break
        for u in rows:
            patch = {}
            email = (u.get("email") or "").strip()
            if "emailVerified" not in u:
                patch["emailVerified"] = bool(email and u.get("identities"))
            if email and not u.get("emailLower"):
                patch["emailLower"] = email.lower()
            if patch:
                store.update("users", u["uid"], patch)
                stats["usersUpdated"] += 1
            ver = patch.get("emailVerified", u.get("emailVerified"))
            low = patch.get("emailLower", u.get("emailLower"))
            if ver and low and store.get("emails", low) is None:
                store.set("emails", low, {"uid": u["uid"]})
                stats["emailIndexCreated"] += 1
        offset += 200
    store.set("settings", "schema", {"version": SCHEMA_VERSION})
    log.info("migrated schema %s -> %s: %s", cur, SCHEMA_VERSION, stats)
    return stats

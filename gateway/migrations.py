"""Idempotent, non-destructive data migrations, run automatically after the database connects (and via scripts/migrate.py).

v2 (kept): users from 1.x are marked emailVerified when they have a GitHub identity; unique-email index documents are created.
v3 (free platform): the payment/plan system is gone. Users lose their `planId/planSource/planExpiresAt/quotaOverride` fields (they are
    ignored anyway); API keys, sessions and request logs are untouched, so every existing key keeps working. Legacy collections
    (plans, subscriptions, transactions, meters, plan_history, webhook_events, proxy_usage, integration settings) are NOT deleted
    automatically: they are dormant and unread. Delete them explicitly with `python scripts/migrate.py --purge-billing`."""
from __future__ import annotations

import logging

log = logging.getLogger("gateway.migrate")
SCHEMA_VERSION = 3
LEGACY_FIELDS = ("planId", "planSource", "planExpiresAt", "quotaOverride")
LEGACY_COLLECTIONS = ("plans", "subscriptions", "transactions", "meters", "plan_history", "webhook_events", "proxy_usage", "integrations")


def run_migrations(store) -> dict:
    cur = (store.get("settings", "schema") or {}).get("version", 1)
    stats = {"from": cur, "to": SCHEMA_VERSION, "usersUpdated": 0, "emailIndexCreated": 0, "legacyFieldsRemoved": 0}
    if cur >= SCHEMA_VERSION:
        return stats
    offset = 0
    while True:
        rows = store.query("users", order_by="createdAt", limit=200, offset=offset)
        if not rows:
            break
        for u in rows:
            patch, email = {}, (u.get("email") or "").strip()
            if "emailVerified" not in u:
                patch["emailVerified"] = bool(email and u.get("identities"))
            if email and not u.get("emailLower"):
                patch["emailLower"] = email.lower()
            drop = [f for f in LEGACY_FIELDS if f in u]
            if patch or drop:
                doc = {**u, **patch}
                for f in drop:
                    doc.pop(f, None)
                store.set("users", u["uid"], doc)       # whole-document write so removed fields are really gone
                stats["usersUpdated"] += 1
                stats["legacyFieldsRemoved"] += len(drop)
            if doc_ver := (patch.get("emailVerified", u.get("emailVerified"))):
                low = patch.get("emailLower", u.get("emailLower"))
                if doc_ver and low and store.get("emails", low) is None:
                    store.set("emails", low, {"uid": u["uid"]})
                    stats["emailIndexCreated"] += 1
        offset += 200
    store.set("settings", "schema", {"version": SCHEMA_VERSION})
    log.info("migrated schema %s -> %s: %s", cur, SCHEMA_VERSION, stats)
    return stats


def purge_billing(store) -> dict:
    """Explicit, irreversible removal of the dormant billing collections. Only runs when an operator asks for it."""
    return {c: store.delete_where(c, []) for c in LEGACY_COLLECTIONS}

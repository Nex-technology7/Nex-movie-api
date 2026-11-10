"""Run data migrations manually (they also run automatically at startup): DATABASE_URL=... python scripts/migrate.py
Add --purge-billing to ALSO delete the dormant legacy billing collections (plans, transactions, subscriptions, meters, ...). Irreversible."""
import sys

from gateway.config import Settings
from gateway.migrations import purge_billing, run_migrations
from gateway.store import build_store

store = build_store(Settings())
if store is None:
    raise SystemExit("No database configured (set DATABASE_URL or SQLITE_PATH).")
print(run_migrations(store))
if "--purge-billing" in sys.argv:
    print("purged legacy billing collections:", purge_billing(store))

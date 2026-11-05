"""Run data migrations manually (they also run automatically at startup): DATABASE_URL=... python scripts/migrate.py"""
from gateway.config import Settings
from gateway.migrations import run_migrations
from gateway.store import build_store

store = build_store(Settings())
if store is None:
    raise SystemExit("No database configured (set DATABASE_URL or SQLITE_PATH).")
print(run_migrations(store))

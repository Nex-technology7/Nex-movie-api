"""Documented bootstrap alternative to ADMIN_GITHUB_IDS: grant/revoke the stored admin role for someone who has signed in at least once.
Usage:  DATABASE_URL=... python scripts/grant_admin.py <github-login-or-numeric-id> [--revoke]"""
import sys

from gateway.config import Settings
from gateway.store import build_store

if len(sys.argv) < 2:
    sys.exit(__doc__)
who, revoke = sys.argv[1], "--revoke" in sys.argv
store = build_store(Settings())
if store is None:
    sys.exit("No database configured (set DATABASE_URL or SQLITE_PATH).")
ident = store.get("identities", f"gh_{who}") if who.isdigit() else next(iter(store.query("identities", [("login", "==", who)], limit=1)), None)
if not ident:
    sys.exit("No such GitHub account has signed in yet. Sign in once with it, then rerun.")
store.update("users", ident["uid"], {"role": None if revoke else "admin"})
print(("Revoked admin role from" if revoke else "Granted admin role to"), who)

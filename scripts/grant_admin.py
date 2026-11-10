"""Bootstrap an administrator for someone who has already signed in or registered once.
Usage:  DATABASE_URL=... python scripts/grant_admin.py <email | github-login | numeric-github-id> [--revoke]
(E-mail/password accounts are unverified by design, so ADMIN_BOOTSTRAP_EMAIL cannot promote them; this script can.)"""
import sys

from gateway.config import Settings
from gateway.store import build_store

if len(sys.argv) < 2:
    sys.exit(__doc__)
who, revoke = sys.argv[1], "--revoke" in sys.argv
store = build_store(Settings())
if store is None:
    sys.exit("No database configured (set DATABASE_URL or SQLITE_PATH).")
if "@" in who:
    h = store.get("emails", who.strip().lower())
    uid = h["uid"] if h else None
else:
    ident = store.get("identities", f"gh_{who}") if who.isdigit() else next(iter(store.query("identities", [("login", "==", who)], limit=1)), None)
    uid = ident["uid"] if ident else None
if not uid:
    sys.exit("No such account. Sign in or register once with it, then rerun.")
store.update("users", uid, {"role": None if revoke else "admin"})
print(("Revoked admin role from" if revoke else "Granted admin role to"), who)

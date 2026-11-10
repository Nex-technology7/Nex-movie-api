# Migrations and upgrading from the paid version

Migrations run at startup (`gateway/migrations.py`) and with `python scripts/migrate.py`. They are idempotent.

**Schema v3 (this release):**
- Users lose `planId`, `planSource`, `planExpiresAt`, `quotaOverride` (nothing reads them any more).
- **API keys, sessions, users and request logs are untouched: every existing key keeps working** (key format and hashing are unchanged, so keep `KEY_HASH_PEPPER`).
- Existing GitHub users keep their accounts; unique-email index documents are created where missing.
- Legacy billing collections (`plans, subscriptions, transactions, meters, plan_history, webhook_events, proxy_usage, integrations`) are **left in place, dormant**.
  Because they are financial records, nothing deletes them automatically. When you are sure you no longer need them:
  `python scripts/migrate.py --purge-billing` (irreversible).
- Remove the old Flutterwave webhook in your Flutterwave dashboard; this app no longer has `/webhooks/flutterwave`.

**Behaviour changes to be aware of:** email verification and e-mail password reset are gone (no mail dependency). New email/password accounts are
unverified and sign in immediately; an administrator can issue a temporary password (Admin > Users > Reset password).
Previously stored API keys keep their old prefix format (`nma_live_…`).

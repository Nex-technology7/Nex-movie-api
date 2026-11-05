# Database migrations (V1 → V2)
Automatic, idempotent, run at startup after the database connects (also `python scripts/migrate.py`). No downtime, no data loss; admin plan edits are preserved.
1. **Users:** `emailVerified` set (true for V1 users that have a GitHub identity **and** an email — V1 only stored GitHub-verified emails; false otherwise); `emailLower` backfilled.
2. **Unique email index:** `emails/<lowercase>` → uid created for verified users when free.
3. **Plans:** new entitlements `stream`, `download`, `proxy` and `maxResolution` are **added** to existing plan documents; existing values (including admin edits) are never overwritten.
4. **New collections** (created on first use): `auth_tokens`, `proxy_usage`, `proxy_slots`; request logs gain `category`/`bytes` fields (older rows show as "other").
5. Schema version stored in `settings/schema` (`version: 2`).
**Rollback:** V1 ignores the new fields; to roll back, redeploy V1 (data remains valid).

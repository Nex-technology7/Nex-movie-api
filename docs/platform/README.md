# Nex Movie API Developer Platform
A FastAPI gateway + monochrome developer console around the unmodified `moviebox_api` library (Unlicense; attribution preserved). The original library and CLI are untouched.

## Architecture
```
Browser ── GitHub OAuth (server-side code flow) ──► session cookie ──► /api/console, /api/admin  (cookie + X-CSRF-Token)
Client  ── X-API-Key ───────────────────────────────────────────────► /api/v1                    (key hash lookup)
FastAPI ── SQL document store ► PostgreSQL (prod) | SQLite (single instance)      FastAPI ── moviebox_api ► upstream
Optional (all OFF by default): Flutterwave · Resend email · Redis
```
One Docker service serves API + static console. It **starts with zero configuration**: without a database or GitHub app the public site, docs, `/health` and `/ready` still work and sign-in shows what is missing.

## Library audit (what is exposed)
Search, Trending, Homepage, Hot, PopularSearch, SearchSuggestion, MovieDetails/TVSeriesDetails, Downloadable*FilesDetail (files + subtitles + qualities) and — via a thin subclass that fixes the library's un-instantiable abstract class — StreamFilesDetail. Details in `STREAMING.md`. **Not exposed:** `Recommend`, downloaders/automation (no background job system), anything that would bypass provider restrictions.

## Storage (`gateway/store.py`)
Generic documents `(collection, id, JSON)` in one table; parameterised SQL; strict field-name validation; atomic `transact()` (row/advisory locks on PostgreSQL, `BEGIN IMMEDIATE` on SQLite). Collections: `users`, `identities`, `sessions`, `oauth_states`, `api_keys`, `plans`, `plan_history`, `meters`, `subscriptions`, `transactions`, `flw_transactions`, `webhook_events`, `authfail`, `request_logs`, `security_events`, `audit_logs`, `settings`. TTL collections are purged every 10 minutes. Expression indexes are created automatically.

## Behaviour contracts
- **Auth:** GitHub (OAuth) and email/password (needs the optional email integration; see `EMAIL_AUTH.md`). Single-use `state` (random 256-bit, 10 min, bound to the browser by an HttpOnly cookie) → server exchanges the code with the client secret, verifies the identity via the GitHub API, discards the token. Sessions: random token (only SHA-256 stored), HttpOnly + SameSite=Lax + Secure (`__Host-` prefix on HTTPS), 7-day absolute / 24 h idle, new token every login, CSRF token + Origin check on every write, `logout`/`logout-all`, suspension deletes sessions.
- **Admin:** never automatic; `ADMIN_GITHUB_IDS`/`ADMIN_GITHUB_LOGINS`, a **verified** email in `ADMIN_BOOTSTRAP_EMAIL`, or a stored role granted by another admin; recomputed from the database on every admin request. Env-configured admins cannot be demoted in the UI; nobody can change their own role.
- **Keys:** `nma_live_…`/`nma_test_…` (256-bit), hash only (HMAC-SHA256 with `KEY_HASH_PEPPER` if set), constant-time compare, shown once, max 10 active, immediate revocation, header-only. Test keys are a label (same quota/upstream).
- **Metering:** one atomic transaction per request (rate limit + concurrency lease + UTC-month quota); rejected/invalid requests cost nothing; upstream 502/504 refunded; `/api/v1/usage` free; fail-closed 503 if metering is unavailable. Optional Redis meter (Lua) with automatic database fallback.
- **Plans:** four, seeded without overwriting edits; `files` is a real entitlement; paid periods expire back to Free.
- **Optional integrations:** see `ENVIRONMENT.md`, `BILLING.md`. Credentials make an integration *configured*; only an explicit admin *Validate & enable* activates it (and changing credentials switches it off again). Secrets are write-only.
- **Privacy:** masked IPs (`a.b.c.xxx`), device category + browser family, MAC unavailable (stated plainly), log retention, export and deletion (payment records kept without email).
- **Content responsibility:** you must have the right to access/download anything you retrieve. This service does not bypass DRM, paywalls or access controls.

## Local run
```bash
pip install . -r requirements-gateway.txt
APP_ENV=development SQLITE_PATH=./dev.db PUBLIC_BASE_URL=http://localhost:8000 GITHUB_CLIENT_ID=… GITHUB_CLIENT_SECRET=… ADMIN_GITHUB_IDS=… \
  uvicorn gateway.main:app_factory --factory --reload
pytest tests/gateway            # TEST_STORE=sqlite pytest tests/gateway  runs the suite on the SQL store too
```

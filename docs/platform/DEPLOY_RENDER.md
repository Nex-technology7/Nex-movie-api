# Deploy on Render
**Status: configuration written and parsed (YAML); NOT deployed or verified on Render; the Docker image was NOT built in the authoring sandbox (no Docker).**

## What gets created (render.yaml)
One **Docker web service** (`/health` check, binds `0.0.0.0:$PORT`) + one **managed PostgreSQL** database (`DATABASE_URL` injected). PostgreSQL is genuinely required for accounts, keys and usage, so it is part of the blueprint; no Redis and no third-party BaaS are needed. Check the database `plan:` value against Render's current Postgres plans (free databases expire; use a paid plan for production).

## Steps
1. Push the repo to GitHub.
2. Render → **New → Blueprint** → select the repo. When prompted, enter `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `ADMIN_GITHUB_IDS` — or leave them blank to deploy first and add them later (the site still loads and says sign-in isn't configured yet).
3. Create the GitHub OAuth App using the service URL (`docs/platform/GITHUB_OAUTH_SETUP.md`). No `PUBLIC_BASE_URL` is needed on `*.onrender.com`; set it if you add a custom domain (and update the GitHub app URLs).
4. Optional features need no redeploy of code: add `FLW_*`, `RESEND_*`, `REDIS_URL`, `SETTINGS_ENCRYPTION_KEY` in the Render dashboard, or configure/enable them in **Admin → Integrations**.
5. **Smoke test:** `GET /health` → `{"status":"ok"}`; `GET /ready` → `ready` (or `setup-required` before DB/GitHub are set); open the site; sign in with GitHub; create a key; `curl -H "X-API-Key: …" https://<host>/api/v1/usage`.
## Operations
Logs: dashboard → Logs. Rollback: Events → previous deploy → Rollback. Backups: Render Postgres backups (plan-dependent). Schema: created automatically (`CREATE TABLE IF NOT EXISTS`, idempotent; plans seeded without overwriting edits). Expired sessions/logs are purged by a background task every 10 minutes.
## Health vs readiness
`/health` = liveness, always 200. `/ready` = 200 when the service can do what it is configured to do; **503 only if a database is configured but unreachable** (secrets never appear in the response).

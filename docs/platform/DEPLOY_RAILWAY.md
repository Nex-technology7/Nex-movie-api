# Deploy on Railway (secondary target)
**Status: `railway.json` written and parsed; NOT deployed or verified. Check it against Railway's current docs.**
1. New Project → Deploy from GitHub repo (Dockerfile builder, `/health` check from `railway.json`).
2. Add the **PostgreSQL** plugin; in the service Variables set `DATABASE_URL` = the plugin's reference variable.
3. Variables: `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `ADMIN_GITHUB_IDS`, `PUBLIC_BASE_URL` (Railway does not provide `RENDER_EXTERNAL_URL`; use your generated domain), `TRUSTED_PROXY_HOPS=1`, `KEY_HASH_PEPPER`.
4. Everything else is optional (see `ENVIRONMENT.md`). Smoke test as in the Render guide.

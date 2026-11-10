# Deploy on Render

1. Push this repository to GitHub.
2. Render > New > **Blueprint** > pick the repo. `render.yaml` creates the Docker web service and a PostgreSQL database.
   (Check the database `plan` name against Render's current plans.) `KEY_HASH_PEPPER` is generated for you.
3. Deploy. Health check: `/health`. The container runs
   `uvicorn gateway.main:app_factory --factory --host 0.0.0.0 --port $PORT --no-proxy-headers`.
4. Open the site, register at **#/register**, then make yourself admin with a Render Shell:
   `python scripts/grant_admin.py you@example.com` (or set `ADMIN_GITHUB_IDS` and use GitHub sign-in).
5. Optional: GitHub sign-in ([GITHUB_OAUTH_SETUP.md](GITHUB_OAUTH_SETUP.md)).

Migrations run automatically at startup, are idempotent and non-destructive ([MIGRATIONS.md](MIGRATIONS.md)). Redis is not used.
If the database is briefly unreachable the site still serves; accounts and the API return 503 until it reconnects (retried every 10 s).
Nothing depends on Vercel or Node.

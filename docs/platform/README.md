# Nex Movie API: platform guide

A FastAPI developer platform around the `moviebox_api` Python library: free API keys, unlimited usage, a white-and-purple dashboard,
admin console, interactive docs and playground. **No payments, no plans, no quotas.**

| Topic | File |
|---|---|
| Deploy on Render | [DEPLOY_RENDER.md](DEPLOY_RENDER.md) (Railway: [DEPLOY_RAILWAY.md](DEPLOY_RAILWAY.md)) |
| Every environment variable | [ENVIRONMENT.md](ENVIRONMENT.md) |
| Data migrations and upgrading from the paid version | [MIGRATIONS.md](MIGRATIONS.md) |
| Streaming, downloads, qualities, subtitles | [STREAMING.md](STREAMING.md) |
| Security and privacy | [SECURITY_PRIVACY.md](SECURITY_PRIVACY.md) |
| GitHub sign-in (optional) | [GITHUB_OAUTH_SETUP.md](GITHUB_OAUTH_SETUP.md) |
| What changed / what was verified | [CHANGELOG.md](CHANGELOG.md) · [TEST_REPORT.md](TEST_REPORT.md) |

## Layout
```
gateway/            FastAPI app (main.py = app factory)
  access.py         API-key auth: X-API-Key / Bearer, instant revocation, no quotas
  catalog.py        single source of truth for the docs, playground and the docs-sync test
  routes_public.py  discovery, search, details, recommendations, usage      (/api/v1)
  routes_media.py   movie/series: qualities, stream, download, subtitles     (/api/v1)
  routes_console.py developer dashboard API: keys, analytics, playground, account
  routes_admin.py   admin API: users, endpoints, logs, errors, streams, system
  upstream.py       async adapters over moviebox_api, caching, mirror probe
  stats.py          log aggregation used by both dashboards
  web/              the front end (vanilla ES modules, no build step, CSP-safe)
src/moviebox_api/   the provider library (Python)
tests/unit/         framework-free tests (python -m unittest discover -s tests/unit)
tests/gateway/      FastAPI tests (pytest tests/gateway)
```
There is **no front-end build**: `gateway/web` is served as-is by FastAPI (`StaticFiles`). No Node, no Next.js, no Vercel.

## Run locally
```bash
pip install . -r requirements-gateway.txt
SQLITE_PATH=./nex.db APP_ENV=development uvicorn gateway.main:app_factory --factory --reload
# register at http://localhost:8000/#/register, then make yourself admin:
SQLITE_PATH=./nex.db python scripts/grant_admin.py you@example.com
```

## Becoming administrator
Admins are re-derived from the database on every admin request. Options: `ADMIN_GITHUB_IDS` / `ADMIN_GITHUB_LOGINS` (GitHub sign-in), or
`python scripts/grant_admin.py <email|github-login|github-id>` after the person has registered once. Admins can also promote others in Admin > Users.

# Environment variables

Nothing is needed to *start*: with no variables the site, docs, `/health` and `/ready` work and the app reports "setup required".
There are **no** payment, e-mail or cache-server variables. See `.env.example`.

## Needed for accounts and API keys
| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL URL (Render injects it from `render.yaml`). Local alternative: `SQLITE_PATH`. |
| `KEY_HASH_PEPPER` | Strongly recommended: secret mixed into API-key hashes (without it plain SHA-256 is used). Render generates it. **Never change it after keys exist** (all keys would stop validating). |
| `PUBLIC_BASE_URL` | Public https URL. Falls back to `RENDER_EXTERNAL_URL`. Needed for GitHub OAuth and secure cookies. |

## Optional
| Variable | Default | Purpose |
|---|---|---|
| `GITHUB_CLIENT_ID` / `GITHUB_CLIENT_SECRET` | unset | Enables "Continue with GitHub". Email + password always works. |
| `ADMIN_GITHUB_IDS`, `ADMIN_GITHUB_LOGINS`, `ADMIN_BOOTSTRAP_EMAIL` | unset | Administrators (see platform README). |
| `UPSTREAM_TIMEOUT_SECONDS` | 20 | Provider call timeout. |
| `CATALOGUE_CACHE_SECONDS` | 300 | In-process cache for search/trending/details. Stream/download URLs are never cached by this. |
| `MEDIA_CACHE_SECONDS` | 60 | Max age of the title lookup used to resolve media requests. |
| `LOG_RETENTION_DAYS` | 90 | Request logs older than this are purged; all statistics cover this window. |
| `TRUSTED_PROXY_HOPS` | 1 | Reverse proxies in front of the app (Render = 1). |
| `ALLOWED_ORIGINS` | empty | Comma-separated origins allowed for cross-origin browser calls. |
| `ABUSE_BURST_PER_KEY_PER_MINUTE` | 600 | Flood protection per key (HTTP 429 `abuse_protection`). Not a quota; `0` disables. Counted per instance. |
| `ABUSE_PROXY_STREAMS_PER_KEY` | 6 | Simultaneous `mode=proxy` relays per key. `0` disables. |
| `SESSION_DAYS`, `SESSION_IDLE_HOURS`, `PASSWORD_MIN_LENGTH` | 7 / 24 / 10 | Sign-in hardening. |
| `APP_ENV` | development | `production` forces secure cookies/HSTS and forbids the in-memory store. |
| `PORT` | 8000 | Injected by Render; the container binds `0.0.0.0:$PORT`. |

Removed from earlier versions (ignored if still set): `FLW_*`, `RESEND_API_KEY`, `EMAIL_FROM`, `REDIS_URL`, `SETTINGS_ENCRYPTION_KEY`, and every plan/quota/pricing setting.
Secrets stay server-side: the front end receives no environment values.

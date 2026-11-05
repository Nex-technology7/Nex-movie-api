# Changelog
## 3.0.0 — Streaming, downloads, quality selection, email accounts, Liquid Glass UI
- **Streaming & downloads:** `/api/v1/movie/*` and `/api/v1/series/*` (search, details, episodes, qualities, stream, download) with `quality`, `mode=json|redirect|proxy`, subtitles, season/episode selection. Real provider data only; unavailable qualities are errors, never substitutes. See `STREAMING.md`.
- **Optional bandwidth-protected proxy** (HTTP Range, caps, SSRF guard) — off by default.
- **Plans/usage:** `stream`, `download`, `proxy` entitlements and `maxResolution` per plan; usage and admin analytics split by search/details/qualities/stream/download.
- **Auth:** email/password registration, verification, reset, change (scrypt); `ADMIN_BOOTSTRAP_EMAIL` matches a verified email only; verified-email account linking; pre-hijacking defence. See `EMAIL_AUTH.md`.
- **UI:** complete Liquid Glass redesign, light/dark themes with persisted switcher, responsive, loading/empty/error states, new auth pages and docs with cURL/Python/JavaScript examples.
- **Migration:** automatic v2 migration (`MIGRATIONS.md`).
## 2.0.0 — Production-readiness upgrade (Firebase removed)
- **Auth:** Firebase Authentication removed. GitHub OAuth authorization-code flow (single-use state + cookie binding, server-side identity verification, HttpOnly/SameSite/Secure session cookies, idle + absolute expiry, per-session CSRF token + Origin check, logout/logout-all, safe account linking/unlinking). Admin rights derived server-side only (`ADMIN_GITHUB_IDS/LOGINS` or stored role).
- **Storage:** Firestore removed. PostgreSQL (production) / SQLite (single instance) JSON-document store with atomic transactions; TTL purge task; memory store for tests only.
- **Optional integrations (all disabled by default):** Flutterwave, Email (Resend), Redis. Auto-detected from environment; admin Integrations page with status, connectivity tests, validate-before-enable, encrypted write-only secret storage.
- **Startup:** the app starts and serves the public site, docs and health checks with zero configuration ("setup-required" mode); database outages degrade instead of crash; `/health` (liveness) and `/ready` (readiness).
- **Hosting:** Dockerfile/render.yaml updated (web service + managed PostgreSQL); `.env.example` split into REQUIRED/OPTIONAL; PUBLIC_BASE_URL derived from `RENDER_EXTERNAL_URL`.
- **UI:** payment UI hidden when payments are inactive; GitHub sign-in; Integrations and role management in Admin. Branding, endpoints, plans, dashboard unchanged.
- **Breaking:** all sessions/users from 1.x (Firebase) are not migrated (1.x was never deployed).

## 1.1.0 — Nex Movie API remediation
**Branding:** product renamed to **Nex Movie API** (UI, titles, docs, OpenAPI, Render service name).
**Security/infra fixes found in audit**
- Concurrency limit and failed-auth throttle moved from process memory to shared Firestore (multi-instance safe); concurrency uses expiring leases.
- Rate limit + concurrency + quota merged into ONE atomic transaction: no double-spend, rejected requests cost nothing, fail-closed on counter outage.
- Client IP no longer trusts the first (spoofable) `X-Forwarded-For` entry; trusted-hop parsing + `--no-proxy-headers`.
- API keys: new format `nma_live_` / `nma_test_`; optional HMAC pepper; constant-time hash compare.
- Validation-rejected and plan-restricted requests are no longer charged.
- Admin user search/filter rewritten so every query has a documented index; index coverage test added; `statusClass` field for error analytics.
**Features**
- Flutterwave v3 checkout, server-side verification, signed webhook, atomic idempotent grants, subscriptions, transaction history, admin payments page, refund recording. See `BILLING.md`.
- Plan entitlements (`files` endpoint gated by plan), `periodDays`, plan seeding that never overwrites edits.
- Payment records survive account deletion with PII removed.
**Breaking:** old `mvk_` keys are not accepted; `usage_counters`, `ratelimits`, `billing_ledger` collections replaced by `meters`, `transactions`, `subscriptions`.

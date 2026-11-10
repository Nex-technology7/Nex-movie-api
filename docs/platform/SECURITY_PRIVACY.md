# Security and privacy

- **API keys**: 32+ bytes from `secrets`, stored only as hashes (HMAC-SHA256 with `KEY_HASH_PEPPER`; plain SHA-256 if no pepper is set, so always set one); the full secret is returned once at creation or regeneration.
  Looked up in the database on every request, so revocation, expiry and account suspension apply instantly. Never logged (logs hold the 8-char prefix only).
  Accepted only in `X-API-Key` / `Authorization: Bearer` (never the URL). Failed attempts are throttled per IP in the shared database.
- **Isolation**: every console query is scoped to the signed-in user; foreign key ids return the same 404 as missing ones.
- **Sessions**: opaque random tokens stored hashed, HttpOnly + SameSite=Lax cookies, CSRF header + Origin check on state-changing calls, idle and absolute timeouts.
- **Passwords**: scrypt, policy checks, constant-work login, per-IP and per-email throttling. Password-registered emails are unverified and never grant admin.
- **Admin**: rights re-derived from the database on every request; suspension revokes sessions; all admin actions are audited.
- **Anti-abuse (not quotas)**: per-key burst guard (default 600/min), simultaneous-relay cap, body-size cap, SSRF guard on relayed URLs (http/https only, no credentials, no private/loopback IP literals or local hostnames; DNS names are not re-resolved, which is why only provider-returned URLs are ever fetched).
- **Front end**: strict CSP (`script-src 'self'`, no inline script or style), all dynamic text inserted as text nodes (no innerHTML), `frame-ancestors 'none'`, HSTS in production.
- **Privacy**: IPs are stored masked (last octet hidden); request logs expire after `LOG_RETENTION_DAYS`; users can export or delete their account and data.

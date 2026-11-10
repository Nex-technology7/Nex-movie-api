# Changelog

## 3.0.0: free, unlimited platform
**Removed:** Flutterwave, checkout/verification/webhooks, plans, pricing and billing pages, subscriptions, transactions, paid entitlements, quotas, token/credit metering,
plan-based resolution caps, the admin Integrations screen, Resend/e-mail, Redis, encrypted settings. No payment-related text remains.

**Added (merged from the MovieBox reference, implemented in Python):** recommendations, subtitles endpoints, provider mirror health, `detail_path`-based media lookups
(no search round-trip), single-source endpoint catalogue, Bearer authentication, per-key stats, key expiry, regenerate, in-process TTL cache with single-flight,
pooled relay client, automatic refresh of expired provider URLs, real-data analytics for users and admins, server-side playground, admin password reset.
**Not ported on purpose:** the reference proxy spoofs client IP headers and falls back to public relays to get past 403/426/429 responses. That would bypass provider access controls.

**Changed:** complete white-and-purple liquid-glass redesign (light default, dark optional), new landing page, docs, dashboard and admin console; schema v3 migration (non-destructive).

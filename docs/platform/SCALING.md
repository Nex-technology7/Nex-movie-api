# Scaling and cost notes
- **Metering row:** each account's admission/release is a transaction on `meters/{uid}` (row lock on PostgreSQL). Throughput per account is bounded by lock contention (low tens of requests/second); beyond that enable the optional **Redis** integration (atomic Lua scripts, automatic fallback to the database on error). Switching meters does not migrate in-month counters.
- **SQLite** serialises all writes and is single-instance only (needs a persistent disk, which Render offers on paid plans). Use PostgreSQL for anything multi-instance.
- **Cost per API request:** ~1 key lookup + 1 user read + 1 plan read + 2 transactions (admit/release) + 1 log insert. Raise `LOG_RETENTION_DAYS` cautiously.
- **Request logs** are purged by a background task using `expireAt`; usage charts aggregate the most recent ≤5,000 logs of the window (the quota counter itself is exact).
- Instances are stateless: no in-process counters, caches or sessions. Scale horizontally freely.

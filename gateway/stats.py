"""Framework-free statistics over request logs. Used by the user dashboard and the admin dashboard; every number comes from stored
request-log rows (nothing is hard-coded or simulated). Exact totals use store.count(); breakdowns use up to SAMPLE_CAP recent rows
and report `sampled=True` when the window holds more rows than that."""
from __future__ import annotations

import time
from collections import defaultdict

SAMPLE_CAP = 20000
DAY = 86400


def day_str(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts))


def start_of_day(ts: float) -> float:
    return ts - (ts % DAY)


def percentile(sorted_vals: list[float], p: float) -> float | None:
    if not sorted_vals:
        return None
    i = min(len(sorted_vals) - 1, max(0, int(round(p * (len(sorted_vals) - 1)))))
    return sorted_vals[i]


def summarize(rows: list[dict], days: int, now_ts: float) -> dict:
    """Aggregate request-log rows into totals, per-route/category/status breakdowns and a zero-filled daily series."""
    by_route: dict[str, dict] = defaultdict(lambda: {"count": 0, "errors": 0, "ms": 0.0})
    by_cat, by_status, by_key = defaultdict(int), defaultdict(int), defaultdict(int)
    daily = {day_str(start_of_day(now_ts) - i * DAY): {"requests": 0, "errors": 0} for i in range(days - 1, -1, -1)}
    durs, errors, nbytes = [], 0, 0
    for r in rows:
        err = int(r["status"]) >= 400
        errors += err
        g = by_route[r["route"]]
        g["count"] += 1
        g["errors"] += err
        g["ms"] += r.get("durationMs") or 0
        by_cat[r.get("category") or "other"] += 1
        by_status[str(r["status"])] += 1
        by_key[r.get("keyPrefix") or "?"] += 1
        durs.append(r.get("durationMs") or 0)
        nbytes += int(r.get("bytes") or 0)
        d = daily.get(day_str(r["ts"]))
        if d is not None:
            d["requests"] += 1
            d["errors"] += err
    durs.sort()
    n = len(rows)
    return {"requests": n, "successful": n - errors, "failed": errors, "errorRate": round(errors / n, 4) if n else None,
            "avgDurationMs": round(sum(durs) / n, 1) if n else None, "p95DurationMs": percentile(durs, 0.95), "proxiedBytes": nbytes,
            "byRoute": sorted(({"route": k, "count": v["count"], "errors": v["errors"], "avgMs": round(v["ms"] / v["count"], 1)} for k, v in by_route.items()), key=lambda x: -x["count"]),
            "byCategory": dict(by_cat), "byStatus": dict(by_status), "byKey": dict(by_key),
            "daily": [{"date": d, **v} for d, v in daily.items()]}


def window_rows(store, since: float, extra: list | None = None, cap: int = SAMPLE_CAP):
    """-> (rows newest-first, exact_total, sampled). Exact total comes from COUNT, rows from at most `cap` newest entries."""
    where = [("ts", ">=", since), *(extra or [])]
    total = store.count("request_logs", where)
    rows = store.query("request_logs", where, order_by="ts", desc=True, limit=cap)
    return rows, total, total > len(rows)


def counts(store, since: float, extra: list | None = None) -> dict:
    """Exact counts for a window: total, failed (status >= 400), server errors (>= 500)."""
    where = [("ts", ">=", since), *(extra or [])]
    total = store.count("request_logs", where)
    return {"total": total, "failed": store.count("request_logs", [*where, ("status", ">=", 400)]), "serverErrors": store.count("request_logs", [*where, ("status", ">=", 500)])}

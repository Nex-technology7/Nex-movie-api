"""Shared, atomic metering. ONE database row per account (`meters/{uid}`) holds the per-minute counter, the UTC-month
quota counter and the concurrency leases. Admission is a single transaction, so it is multi-instance safe, cannot
double-spend quota, and never consumes quota for a request that was rejected by the rate or concurrency limit.

Trade-off (documented in docs/platform/SCALING.md): a single row per account is subject to row-lock contention under very high per-account throughput
(~1 sustained write/second guideline; bursts contend and retry). That is fine for Free/Starter/Pro traffic; for very
high sustained per-account throughput enable the OPTIONAL Redis integration (RedisMeter below)."""
from __future__ import annotations

import time

LEASE_PADDING = 15  # seconds added to the upstream timeout so a crashed instance's slot expires on its own


def month_key(ts: float) -> str:
    return time.strftime("%Y%m", time.gmtime(ts))  # UTC billing period


def admit(store, uid: str, plan: dict, token: str, now_ts: float, lease: float) -> dict:
    """Atomically check rate limit, concurrency and quota; on success consume one unit and take a concurrency slot."""
    minute, mk = int(now_ts // 60), month_key(now_ts)

    def fn(tx):
        d = tx.get("meters", uid) or {}
        if d.get("minute") != minute:
            d["minute"], d["minuteCount"] = minute, 0
        if d.get("month") != mk:  # new UTC month: quota resets
            d["month"], d["units"] = mk, 0
        slots = {t: e for t, e in (d.get("slots") or {}).items() if e > now_ts}
        d["slots"] = slots
        if d["minuteCount"] >= plan["requestsPerMinute"]:
            return {"ok": False, "code": "rate_limited", "units": d["units"], "minuteCount": d["minuteCount"], "retryAfter": 60 - int(now_ts % 60)}
        if len(slots) >= plan["concurrency"]:
            return {"ok": False, "code": "concurrency_limited", "units": d["units"], "minuteCount": d["minuteCount"], "retryAfter": 1}
        if d["units"] >= plan["monthlyQuota"]:
            return {"ok": False, "code": "quota_exceeded", "units": d["units"], "minuteCount": d["minuteCount"], "retryAfter": None}
        d["minuteCount"] += 1
        d["units"] += 1
        slots[token] = now_ts + lease
        tx.set("meters", uid, d)
        return {"ok": True, "units": d["units"], "minuteCount": d["minuteCount"]}

    return store.transact(fn)


def release(store, uid: str, token: str, refund: int = 0, now_ts: float | None = None) -> None:
    """Free the concurrency slot and optionally give back quota units (only within the same UTC month)."""
    mk = month_key(now_ts or time.time())

    def fn(tx):
        d = tx.get("meters", uid)
        if not d:
            return
        (d.get("slots") or {}).pop(token, None)
        if refund and d.get("month") == mk:
            d["units"] = max(0, d.get("units", 0) - refund)
        tx.set("meters", uid, d)

    store.transact(fn)


def used_this_month(store, uid: str, now_ts: float | None = None) -> int:
    d = store.get("meters", uid) or {}
    return d.get("units", 0) if d.get("month") == month_key(now_ts or time.time()) else 0


class StoreMeter:
    """Default meter: database transactions (correct across instances on PostgreSQL; single instance on SQLite)."""
    name = "database"

    def __init__(self, store):
        self.store = store

    def admit(self, uid, plan, token, now_ts, lease):
        return admit(self.store, uid, plan, token, now_ts, lease)

    def release(self, uid, token, refund=0, now_ts=None):
        release(self.store, uid, token, refund, now_ts)

    def used(self, uid, now_ts=None):
        return used_this_month(self.store, uid, now_ts)


_ADMIT_LUA = """
local now=tonumber(ARGV[1]); local rpm=tonumber(ARGV[2]); local conc=tonumber(ARGV[3]); local quota=tonumber(ARGV[4])
redis.call('ZREMRANGEBYSCORE',KEYS[3],'-inf',now)
local units=tonumber(redis.call('GET',KEYS[1]) or '0'); local mc=tonumber(redis.call('GET',KEYS[2]) or '0')
if mc>=rpm then return {0,'rate_limited',units,mc} end
if redis.call('ZCARD',KEYS[3])>=conc then return {0,'concurrency_limited',units,mc} end
if units>=quota then return {0,'quota_exceeded',units,mc} end
units=redis.call('INCR',KEYS[1]); redis.call('EXPIRE',KEYS[1],tonumber(ARGV[7]))
mc=redis.call('INCR',KEYS[2]); redis.call('EXPIRE',KEYS[2],120)
redis.call('ZADD',KEYS[3],now+tonumber(ARGV[6]),ARGV[5]); redis.call('EXPIRE',KEYS[3],tonumber(ARGV[6])+60)
return {1,'ok',units,mc}
"""
_RELEASE_LUA = """
redis.call('ZREM',KEYS[2],ARGV[1])
local refund=tonumber(ARGV[2])
if refund>0 then local u=tonumber(redis.call('GET',KEYS[1]) or '0'); if u>0 then redis.call('DECRBY',KEYS[1],math.min(u,refund)) end end
return 1
"""


class RedisMeter:
    """Optional Redis meter (atomic Lua scripts). UNTESTED against a live Redis in the authoring environment.
    On any Redis error the caller falls back to the database meter (counters then diverge until Redis returns; documented)."""
    name = "redis"

    def __init__(self, url: str):
        import redis
        self.r = redis.Redis.from_url(url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2)
        self._admit, self._release = self.r.register_script(_ADMIT_LUA), self.r.register_script(_RELEASE_LUA)

    def admit(self, uid, plan, token, now_ts, lease):
        minute, mk = int(now_ts // 60), month_key(now_ts)
        out = self._admit(keys=[f"nex:q:{uid}:{mk}", f"nex:r:{uid}:{minute}", f"nex:c:{uid}"],
                          args=[now_ts, plan["requestsPerMinute"], plan["concurrency"], plan["monthlyQuota"], token, lease, 45 * 86400])
        ok, code, units, mc = bool(out[0]), out[1], int(out[2]), int(out[3])
        if ok:
            return {"ok": True, "units": units, "minuteCount": mc}
        return {"ok": False, "code": code, "units": units, "minuteCount": mc, "retryAfter": None if code == "quota_exceeded" else (60 - int(now_ts % 60) if code == "rate_limited" else 1)}

    def release(self, uid, token, refund=0, now_ts=None):
        self._release(keys=[f"nex:q:{uid}:{month_key(now_ts or time.time())}", f"nex:c:{uid}"], args=[token, refund])

    def used(self, uid, now_ts=None):
        return int(self.r.get(f"nex:q:{uid}:{month_key(now_ts or time.time())}") or 0)

"""Small, bounded, in-process caches. No external service. Catalogue answers are cached briefly; media (stream/download) URLs are
NOT cached here at all (see upstream.media_options, which keeps only a short-lived title lookup)."""
from __future__ import annotations

import asyncio
import threading
import time
from collections import OrderedDict
from typing import Any, Awaitable, Callable


class TTLCache:
    """Async-friendly TTL + LRU cache with single-flight: concurrent misses for one key run the loader once."""

    def __init__(self, max_items: int = 512):
        self.max, self._d, self._lock = max_items, OrderedDict(), threading.Lock()
        self._inflight: dict[Any, asyncio.Future] = {}
        self.hits = self.misses = 0

    def peek(self, key):
        with self._lock:
            hit = self._d.get(key)
            if hit and hit[0] > time.time():
                self._d.move_to_end(key)
                return hit[1]
            if hit:
                self._d.pop(key, None)
        return None

    def put(self, key, value, ttl: float):
        if ttl <= 0:
            return
        with self._lock:
            self._d[key] = (time.time() + ttl, value)
            self._d.move_to_end(key)
            while len(self._d) > self.max:
                self._d.popitem(last=False)

    async def get_or_load(self, key, ttl: float, loader: Callable[[], Awaitable[Any]]):
        v = self.peek(key)
        if v is not None:
            self.hits += 1
            return v
        self.misses += 1
        fut = self._inflight.get(key)
        if fut is not None:
            return await asyncio.shield(fut)
        fut = asyncio.get_running_loop().create_future()
        self._inflight[key] = fut
        try:
            value = await loader()
            self.put(key, value, ttl)
            fut.set_result(value)
            return value
        except BaseException as e:
            fut.set_exception(e)
            fut.exception()  # mark retrieved so un-awaited futures do not warn
            raise
        finally:
            self._inflight.pop(key, None)

    def stats(self) -> dict:
        with self._lock:
            return {"items": len(self._d), "hits": self.hits, "misses": self.misses}


class SlidingLimiter:
    """Anti-abuse burst limiter (per process). limit <= 0 disables it. This protects the infrastructure from floods; with the default
    ceiling no ordinary integration will ever notice it, and it is not a plan or quota."""

    def __init__(self):
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()
        self._last_sweep = time.time()

    def hit(self, key: str, limit: int, window: float = 60.0) -> tuple[bool, int]:
        if limit <= 0:
            return True, 0
        t = time.time()
        with self._lock:
            arr = [x for x in self._hits.get(key, ()) if x > t - window]
            if len(arr) >= limit:
                self._hits[key] = arr
                return False, max(1, int(arr[0] + window - t) + 1)
            arr.append(t)
            self._hits[key] = arr
            if t - self._last_sweep > 120:  # drop idle keys so memory stays bounded
                self._last_sweep = t
                for k in [k for k, v in self._hits.items() if not v or v[-1] < t - window]:
                    self._hits.pop(k, None)
        return True, 0

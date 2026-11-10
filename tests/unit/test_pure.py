"""Framework-free tests (stdlib unittest; no FastAPI/httpx needed). Run: python -m unittest discover -s tests/unit -v"""
import asyncio, importlib.util, os, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
import types
# gateway/__init__ is import-safe; stub only `anyio` if absent is NOT needed for these modules.
from gateway import stats as st, media, security, localauth as la, passwords as pw, migrations
from gateway.store import MemoryStore, SQLStore
from gateway.cache import TTLCache, SlidingLimiter
from gateway.config import Settings

def _load(name):
    s = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(__file__), "..", "..", "gateway", name + ".py")); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m

def stores():
    d = tempfile.mkdtemp(); return [MemoryStore(), SQLStore("sqlite", os.path.join(d, "t.db"))]

class Keys(unittest.TestCase):
    def test_generate_hash_validate(self):
        k, h, prefix = security.generate_api_key("live", "pep")
        self.assertTrue(security.key_looks_valid(k)); self.assertEqual(h, security.hash_key(k, "pep")); self.assertNotEqual(h, security.hash_key(k, "other"))
        self.assertNotIn(k, h); self.assertTrue(k.startswith(prefix)); self.assertFalse(security.key_looks_valid(k[:-3] + "!!!"))
        self.assertNotEqual(k, security.generate_api_key("live")[0])
class Store(unittest.TestCase):
    def test_crud_query_count(self):
        for s in stores():
            for i in range(5): s.set("request_logs", f"r{i}", {"ts": 100 + i, "status": 200 if i < 3 else 500, "keyId": "k1", "route": "/a"})
            self.assertEqual(s.count("request_logs"), 5); self.assertEqual(s.count("request_logs", [("status", ">=", 400)]), 2)
            self.assertEqual([r["ts"] for r in s.query("request_logs", [("keyId", "==", "k1")], order_by="ts", desc=True, limit=2)], [104, 103])
            s.update("request_logs", "r0", {"bytes": 9}); self.assertEqual(s.get("request_logs", "r0")["bytes"], 9)
            self.assertEqual(s.delete_where("request_logs", []), 5)
class Stats(unittest.TestCase):
    def test_summarize_and_window(self):
        now = 1_700_000_000.0; rows = [{"ts": now - 10, "route": "/a", "status": 200, "durationMs": 10, "category": "search", "keyPrefix": "p"},
                                      {"ts": now - 20, "route": "/a", "status": 502, "durationMs": 30, "category": "search", "keyPrefix": "p", "bytes": 5},
                                      {"ts": now - 90000, "route": "/b", "status": 200, "durationMs": 20, "category": "stream", "keyPrefix": "q"}]
        o = st.summarize(rows, 3, now)
        self.assertEqual((o["requests"], o["failed"], o["successful"]), (3, 1, 2)); self.assertEqual(o["byRoute"][0]["route"], "/a"); self.assertEqual(o["avgDurationMs"], 20.0)
        self.assertEqual(len(o["daily"]), 3); self.assertEqual(sum(d["requests"] for d in o["daily"]), 3); self.assertEqual(o["proxiedBytes"], 5)
        for s in stores():
            for i, r in enumerate(rows): s.set("request_logs", str(i), {**r, "keyId": "k"})
            self.assertEqual(st.counts(s, now - 100000)["total"], 3); self.assertEqual(st.counts(s, now - 100000)["failed"], 1)
            rr, total, sampled = st.window_rows(s, now - 100000); self.assertEqual((len(rr), total, sampled), (3, 3, False))
class Media(unittest.TestCase):
    OPTS = [{"resolution": r, "quality": f"{r}p", "format": "mp4", "_url": "https://cdn.example.com/x.mp4"} for r in (1080, 720, 360)]
    def test_select_has_no_cap(self):
        self.assertEqual(media.select(self.OPTS, "best")[0]["resolution"], 1080); self.assertEqual(media.select(self.OPTS, "worst")[0]["resolution"], 360)
        self.assertEqual(media.select(self.OPTS, "720p")[0]["resolution"], 720); self.assertEqual(media.select(self.OPTS, "hd")[0]["resolution"], 720)
        with self.assertRaises(media.MediaError) as c: media.select(self.OPTS, "2160p")
        self.assertEqual(c.exception.code, "quality_unavailable")
        with self.assertRaises(media.MediaError): media.select(self.OPTS, "bogus")
    def test_build_merge(self):
        o = media.build_options([{"id": "1", "url": "https://c.example/a.mp4", "resolution": 720, "size": 10}], [{"id": "2", "url": "https://c.example/b.mp4", "resolutions": 1080, "size": 20, "duration": 10, "codecName": "h264", "format": "mp4"}])
        q = media.merge_qualities(o); self.assertEqual([x["resolution"] for x in q], [1080, 720]); self.assertTrue(all("allowedByPlan" not in x for x in q))
    def test_ssrf_range_category(self):
        self.assertFalse(media.is_safe_media_url("http://127.0.0.1/x")); self.assertFalse(media.is_safe_media_url("http://10.0.0.1/x")); self.assertTrue(media.is_safe_media_url("https://cdn.example.com/x"))
        self.assertEqual(media.clean_range("bytes=0-99"), "bytes=0-99"); self.assertIsNone(media.clean_range("bytes=0-1,5-9"))
        self.assertEqual(media.category_for("/api/v1/series/subtitles"), "subtitles"); self.assertEqual(media.category_for("/api/v1/recommendations"), "recommendations")
        self.assertEqual(media.category_for("/api/v1/trending"), "discovery"); self.assertEqual(media.category_for("/api/v1/movie/stream"), "stream")
class Auth(unittest.TestCase):
    def test_register_login_without_mail(self):
        for s in stores():
            cfg = Settings(); uid = la.register(s, cfg, "A@Example.com", "correct-horse-9", "Al", "1.1.1.1", time.time())
            u = s.get("users", uid); self.assertFalse(u["emailVerified"]); self.assertEqual(u["status"], "active"); self.assertNotIn("planId", u)
            self.assertEqual(la.login(s, cfg, "a@example.com", "correct-horse-9", "1.1.1.1", time.time()), uid)
            with self.assertRaises(la.AuthError) as e: la.login(s, cfg, "a@example.com", "wrong-password-1", "1.1.1.1", time.time())
            self.assertEqual(e.exception.code, "invalid_credentials")
            with self.assertRaises(la.AuthError) as e: la.register(s, cfg, "a@example.com", "correct-horse-9", None, "1.1.1.1", time.time())
            self.assertEqual(e.exception.code, "email_in_use")
            with self.assertRaises(la.AuthError) as e: la.register(s, cfg, "b@example.com", "short", None, "1.1.1.1", time.time())
            self.assertEqual(e.exception.code, "weak_password")
class Migrate(unittest.TestCase):
    def test_v3_keeps_keys_and_users(self):
        for s in stores():
            s.set("users", "u1", {"uid": "u1", "email": "x@y.com", "planId": "pro", "planSource": "paid", "quotaOverride": 5, "status": "active", "createdAt": 1, "identities": [{"id": "9"}]})
            s.set("api_keys", "k1", {"id": "k1", "uid": "u1", "hash": "h", "status": "active"}); s.set("transactions", "t", {"uid": "u1"}); s.set("settings", "schema", {"version": 2})
            r = migrations.run_migrations(s); u = s.get("users", "u1")
            self.assertEqual(r["to"], 3); self.assertTrue(all(f not in u for f in migrations.LEGACY_FIELDS)); self.assertEqual(s.get("api_keys", "k1")["hash"], "h"); self.assertIsNotNone(s.get("transactions", "t"))
            self.assertEqual(migrations.run_migrations(s)["usersUpdated"], 0); self.assertEqual(s.get("emails", "x@y.com")["uid"], "u1")
            self.assertEqual(migrations.purge_billing(s)["transactions"], 1); self.assertIsNone(s.get("transactions", "t"))
class Cache(unittest.TestCase):
    def test_singleflight_ttl_limiter(self):
        c, calls = TTLCache(2), []
        async def load(): calls.append(1); await asyncio.sleep(0.05); return "v"
        async def run(): return await asyncio.gather(*(c.get_or_load("k", 5, load) for _ in range(5)))
        self.assertEqual(asyncio.run(run()), ["v"] * 5); self.assertEqual(len(calls), 1)
        c.put("a", 1, 0.01); time.sleep(0.03); self.assertIsNone(c.peek("a"))
        for i in range(5): c.put(i, i, 5)
        self.assertEqual(c.stats()["items"], 2)
        l = SlidingLimiter(); self.assertTrue(all(l.hit("k", 3)[0] for _ in range(3))); self.assertFalse(l.hit("k", 3)[0]); self.assertTrue(l.hit("k", 0)[0])
class Catalog(unittest.TestCase):
    def test_catalog_shape(self):
        c = _load("catalog"); paths = [e["path"] for e in c.ENDPOINTS]; self.assertEqual(len(paths), len(set(paths)))
        ids = {x[0] for x in c.CATEGORIES}
        for e in c.ENDPOINTS:
            self.assertTrue(set(e["categories"]) <= ids); self.assertTrue(e["path"].startswith("/api/v1/")); self.assertTrue(all(k in e["example"] for k in [p["name"] for p in e["params"] if p["required"]]))
        self.assertTrue(ids - {"account"} <= {cat for e in c.ENDPOINTS for cat in e["categories"]})
class Internal(unittest.TestCase):
    def test_no_billing_left(self):
        root = os.path.join(os.path.dirname(__file__), "..", "..", "gateway")
        for f in os.listdir(root):
            if f.endswith(".py"):
                t = open(os.path.join(root, f)).read().lower() if False else (lambda fh: (fh.read().lower(), fh.close())[0])(open(os.path.join(root, f)))
                for bad in ("flutterwave", "flw_", "resend", "redis", "checkout"): self.assertNotIn(bad, t, f"{bad} in {f}")
if __name__ == "__main__": unittest.main()

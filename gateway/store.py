"""Persistent storage. One tiny document model (collection, id, JSON) implemented three ways:
  * SQLStore on PostgreSQL (production, multi-instance safe)   * SQLStore on SQLite (single instance; needs a persistent disk)
  * MemoryStore (tests only; refused in production).
No external BaaS dependency. All SQL is parameterised; field names are validated against a strict pattern."""
from __future__ import annotations

import copy
import json
import re
import sqlite3
import threading
from typing import Any

Where = list[tuple[str, str, Any]]
OPS = {"==": "=", ">=": ">=", "<=": "<=", ">": ">", "<": "<"}
FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,40}$")
TTL_COLLECTIONS = ("request_logs", "authfail", "sessions", "oauth_states", "auth_tokens", "system_events")
# Expression indexes for the hot lookups (partial per collection). Same SQL on SQLite and PostgreSQL.
INDEXES = [("api_keys", "hash"), ("api_keys", "uid"), ("request_logs", "uid"), ("request_logs", "ts"), ("request_logs", "keyId"), ("request_logs", "category"),
           ("request_logs", "status"), ("request_logs", "expireAt"), ("users", "emailLower"), ("users", "createdAt"), ("users", "lastLoginAt"), ("users", "status"),
           ("security_events", "uid"), ("sessions", "uid"), ("sessions", "expireAt"), ("audit_logs", "ts"), ("system_events", "ts"), ("system_events", "expireAt"),
           ("auth_tokens", "expireAt"), ("authfail", "expireAt"), ("oauth_states", "expireAt")]


def _check(field: str) -> str:
    if not FIELD_RE.match(field):
        raise ValueError(f"illegal field name: {field!r}")
    return field


class _DocOps:
    """Operations expressed on top of transact(); shared by the SQL backends."""

    def update(self, col, id_, data):
        def fn(tx):
            d = tx.get(col, id_) or {}
            d.update(data)
            tx.set(col, id_, d)
        self.transact(fn)

    def incr(self, col, id_, field, delta=1, limit=None, extra=None):
        """Atomic check-and-increment. Returns (ok, new_value). Refuses (and writes nothing) when it would exceed `limit`."""
        def fn(tx):
            d = tx.get(col, id_) or {}
            cur = d.get(field, 0)
            if limit is not None and delta > 0 and cur + delta > limit:
                return False, cur
            d[field] = max(0, cur + delta)
            d.update(extra or {})
            tx.set(col, id_, d)
            return True, d[field]
        return self.transact(fn)


class MemoryStore:
    """Thread-safe in-memory implementation with the same contract (tests only)."""

    def __init__(self):
        self._d: dict[str, dict[str, dict]] = {}
        self._lock = threading.RLock()

    def ping(self): return True
    def close(self): pass

    def transact(self, fn):
        with self._lock:
            return fn(_MemTx(self))

    def get(self, col, id_):
        with self._lock:
            return copy.deepcopy(self._d.get(col, {}).get(id_))

    def set(self, col, id_, data):
        with self._lock:
            self._d.setdefault(col, {})[id_] = copy.deepcopy(data)

    def update(self, col, id_, data):
        with self._lock:
            self._d.setdefault(col, {}).setdefault(id_, {}).update(copy.deepcopy(data))

    def delete(self, col, id_):
        with self._lock:
            self._d.get(col, {}).pop(id_, None)

    @staticmethod
    def _match(doc, where: Where):
        ops = {"==": lambda a, b: a == b, ">=": lambda a, b: a is not None and a >= b, "<=": lambda a, b: a is not None and a <= b,
               ">": lambda a, b: a is not None and a > b, "<": lambda a, b: a is not None and a < b}
        return all(ops[op](doc.get(f), v) for f, op, v in where)

    def query(self, col, where: Where | None = None, order_by=None, desc=False, limit=50, offset=0):
        with self._lock:
            rows = [copy.deepcopy(v) for v in self._d.get(col, {}).values() if self._match(v, where or [])]
        if order_by:
            rows.sort(key=lambda r: (r.get(order_by) is None, r.get(order_by)), reverse=desc)
        return rows[offset: offset + limit]

    def count(self, col, where: Where | None = None):
        with self._lock:
            return sum(1 for v in self._d.get(col, {}).values() if self._match(v, where or []))

    def delete_where(self, col, where: Where):
        with self._lock:
            ids = [k for k, v in self._d.get(col, {}).items() if self._match(v, where)]
            for k in ids:
                del self._d[col][k]
            return len(ids)

    def purge(self, now_ts: float) -> int:
        n = 0
        for col in TTL_COLLECTIONS:
            n += self.delete_where(col, [("expireAt", "<", now_ts)])
        return n

    def incr(self, col, id_, field, delta=1, limit=None, extra=None):
        with self._lock:
            doc = self._d.setdefault(col, {}).setdefault(id_, {field: 0})
            cur = doc.get(field, 0)
            if limit is not None and delta > 0 and cur + delta > limit:
                return False, cur
            doc[field] = max(0, cur + delta)
            if extra:
                doc.update(extra)
            return True, doc[field]


class _MemTx:
    def __init__(self, store): self.s = store
    def get(self, col, id_): return copy.deepcopy(self.s._d.get(col, {}).get(id_))
    def set(self, col, id_, data): self.s._d.setdefault(col, {})[id_] = copy.deepcopy(data)
    def delete(self, col, id_): self.s._d.get(col, {}).pop(id_, None)


class _Dialect:
    def __init__(self, name):
        self.name = name
        self.ph = "?" if name == "sqlite" else "%s"

    def field(self, f):
        f = _check(f)
        return f"json_extract(data,'$.{f}')" if self.name == "sqlite" else f"(data->'{f}')"

    def param(self, v):
        if v is None:
            raise ValueError("None is not a supported filter value")
        if self.name == "sqlite":
            return int(v) if isinstance(v, bool) else v
        return json.dumps(v)

    def cmp(self, f, op, v):
        if op not in OPS:
            raise ValueError("bad operator")
        return f"{self.field(f)} {OPS[op]} {self.ph}" + ("::jsonb" if self.name == "postgres" else ""), self.param(v)


def _where_sql(d: _Dialect, where: Where | None):
    parts, params = [], []
    for f, op, v in where or []:
        s, p = d.cmp(f, op, v)
        parts.append(s)
        params.append(p)
    return ("".join(" AND " + s for s in parts)), params


class SQLStore(_DocOps):
    def __init__(self, dialect: str, url_or_path: str):
        self.d = _Dialect(dialect)
        self._lock = threading.RLock()
        if dialect == "sqlite":
            self._conn = sqlite3.connect(url_or_path, check_same_thread=False, isolation_level=None, timeout=30)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._pool = None
        else:
            from psycopg_pool import ConnectionPool  # imported lazily: only needed when DATABASE_URL is used
            self._pool = ConnectionPool(url_or_path, min_size=1, max_size=int(__import__("os").getenv("DB_POOL_MAX", "10")), open=True, timeout=10)
            self._conn = None
        self._migrate()

    # ---- plumbing ----
    def _exec(self, sql, params=(), fetch=False):
        if self._pool is None:
            with self._lock:
                cur = self._conn.execute(sql, params)
                return cur.fetchall() if fetch else cur.rowcount
        with self._pool.connection() as c:
            cur = c.execute(sql, params)
            return cur.fetchall() if fetch else cur.rowcount

    def _migrate(self):
        jt = "TEXT" if self.d.name == "sqlite" else "JSONB"
        self._exec(f"CREATE TABLE IF NOT EXISTS docs (col TEXT NOT NULL, id TEXT NOT NULL, data {jt} NOT NULL, PRIMARY KEY (col, id))")
        for col, f in INDEXES:
            self._exec(f"CREATE INDEX IF NOT EXISTS ix_{col}_{f} ON docs ({self.d.field(f)}) WHERE col = '{col}'")

    def _load(self, raw):
        return json.loads(raw) if isinstance(raw, (str, bytes)) else raw

    @staticmethod
    def _dump(data):
        return json.dumps(data, separators=(",", ":"), default=str)

    def ping(self):
        self._exec("SELECT 1", fetch=True)
        return True

    def close(self):
        if self._pool:
            self._pool.close()
        elif self._conn:
            self._conn.close()

    # ---- CRUD ----
    def get(self, col, id_):
        rows = self._exec(f"SELECT data FROM docs WHERE col = {self.d.ph} AND id = {self.d.ph}", (col, id_), fetch=True)
        return self._load(rows[0][0]) if rows else None

    def _upsert_sql(self):
        v = f"{self.d.ph}::jsonb" if self.d.name == "postgres" else self.d.ph
        return f"INSERT INTO docs (col, id, data) VALUES ({self.d.ph}, {self.d.ph}, {v}) ON CONFLICT (col, id) DO UPDATE SET data = excluded.data"

    def set(self, col, id_, data):
        self._exec(self._upsert_sql(), (col, id_, self._dump(data)))

    def delete(self, col, id_):
        self._exec(f"DELETE FROM docs WHERE col = {self.d.ph} AND id = {self.d.ph}", (col, id_))

    def query(self, col, where: Where | None = None, order_by=None, desc=False, limit=50, offset=0):
        w, params = _where_sql(self.d, where)
        sql = f"SELECT data FROM docs WHERE col = {self.d.ph}{w}"
        if order_by:
            sql += f" ORDER BY {self.d.field(order_by)} {'DESC' if desc else 'ASC'}"
        sql += f" LIMIT {int(limit)} OFFSET {int(offset)}"
        return [self._load(r[0]) for r in self._exec(sql, [col, *params], fetch=True)]

    def count(self, col, where: Where | None = None):
        w, params = _where_sql(self.d, where)
        return int(self._exec(f"SELECT COUNT(*) FROM docs WHERE col = {self.d.ph}{w}", [col, *params], fetch=True)[0][0])

    def delete_where(self, col, where: Where):
        w, params = _where_sql(self.d, where)
        return self._exec(f"DELETE FROM docs WHERE col = {self.d.ph}{w}", [col, *params])

    def purge(self, now_ts: float) -> int:
        return sum(self.delete_where(c, [("expireAt", "<", now_ts)]) for c in TTL_COLLECTIONS)

    # ---- transactions ----
    def transact(self, fn):
        """Atomic read-modify-write. All reads must come before writes inside fn. Retries on deadlock/serialization."""
        if self._pool is None:
            with self._lock:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    out = fn(_SqlTx(self, self._conn))
                    self._conn.execute("COMMIT")
                    return out
                except BaseException:
                    self._conn.execute("ROLLBACK")
                    raise
        import psycopg.errors as pe
        for attempt in range(4):
            try:
                with self._pool.connection() as c:
                    with c.transaction():
                        return fn(_SqlTx(self, c))
            except (pe.DeadlockDetected, pe.SerializationFailure):
                if attempt == 3:
                    raise


class _SqlTx:
    def __init__(self, store: SQLStore, conn):
        self.s, self.c = store, conn

    def get(self, col, id_):
        d = self.s.d
        if d.name == "postgres":  # also serialises creation of rows that do not exist yet
            self.c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{col}:{id_}",))
        rows = self.c.execute(f"SELECT data FROM docs WHERE col = {d.ph} AND id = {d.ph}", (col, id_)).fetchall()
        return self.s._load(rows[0][0]) if rows else None

    def set(self, col, id_, data):
        self.c.execute(self.s._upsert_sql(), (col, id_, self.s._dump(data)))

    def delete(self, col, id_):
        self.c.execute(f"DELETE FROM docs WHERE col = {self.s.d.ph} AND id = {self.s.d.ph}", (col, id_))


def build_store(settings):
    """Pick a backend from configuration. Returns None when nothing is configured (app then runs in setup-required mode)."""
    if settings.store_backend == "memory":
        if settings.production:
            raise RuntimeError("STORE_BACKEND=memory is not allowed in production.")
        return MemoryStore()
    if settings.database_url:
        url = settings.database_url.replace("postgres://", "postgresql://", 1)
        return SQLStore("postgres", url)
    if settings.sqlite_path:
        return SQLStore("sqlite", settings.sqlite_path)
    return None

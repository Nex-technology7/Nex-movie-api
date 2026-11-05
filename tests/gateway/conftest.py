import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from gateway.billing import FlwError
from gateway.config import Settings
from gateway.core import AppState
from gateway.github import GitHubError
from gateway.integrations import IntegrationManager
from gateway.main import create_app
from gateway.sessions import cookie_name, create_session
from gateway.store import MemoryStore, SQLStore
from gateway.upstream import UpstreamError  # noqa: F401  (re-exported for tests)

WEBHOOK_HASH = "test-secret-hash-1234567890"
FLW_ENV = {"FLW_SECRET_KEY": "sk-test-not-real", "FLW_SECRET_HASH": WEBHOOK_HASH}
_CUR = {"state": None}
_SESS: dict = {}

# test personas: token -> (uid, email, github id, github login, extra user fields)
PERSONAS = {
    "tok-alice": ("alice", "alice@example.com", "101", "alice-gh", {}),
    "tok-bob": ("bob", "bob@example.com", "102", "bob-gh", {}),
    "tok-root": ("root", "root@example.com", "1", "root-gh", {}),                  # admin via ADMIN_GITHUB_IDS=1
    "tok-claim": ("carol", "carol@example.com", "103", "carol-gh", {"role": "admin"}),  # admin via stored role
}
# fake GitHub: oauth `code` -> profile
GH_PROFILES = {
    "alice": {"id": "101", "login": "alice-gh", "name": "Alice", "avatar": "https://avatars.githubusercontent.com/u/101", "email": "alice@example.com"},
    "alice2": {"id": "201", "login": "alice-second", "name": "Alice 2", "avatar": None, "email": "alice@example.com"},
    "bob": {"id": "102", "login": "bob-gh", "name": "Bob", "avatar": None, "email": "bob@example.com"},
    "root": {"id": "1", "login": "root-gh", "name": "Root", "avatar": None, "email": "root@example.com"},
    "boss": {"id": "900", "login": "boss", "name": "Boss", "avatar": None, "email": "boss@corp.com"},
    "newbie": {"id": "999", "login": "newbie", "name": "New", "avatar": None, "email": None},   # no verified email
}


class FakeGitHub:
    def __init__(self, settings):
        self.s, self.codes = settings, []

    def redirect_uri(self):
        return f"{self.s.public_base_url}/auth/github/callback"

    async def exchange_code(self, code):
        self.codes.append(code)
        if code not in GH_PROFILES:
            raise GitHubError("GitHub rejected the authorization code.")
        return "gh-token-" + code

    async def fetch_profile(self, token):
        return dict(GH_PROFILES[token.removeprefix("gh-token-")])


class FakeUpstream:
    last_ok = None
    last_error = None
    fail = None

    def health(self):
        return "operational"

    async def _r(self, data):
        if self.fail:
            raise self.fail
        return data

    async def search(self, q, t, page, per_page):
        return await self._r({"items": [{"title": q, "subjectId": "1" * 18}], "pager": {"page": page, "perPage": per_page, "hasMore": False, "nextPage": page, "totalCount": 1}})

    async def trending(self, page, per_page):
        return await self._r({"items": [], "pager": {"page": page, "perPage": per_page, "hasMore": False, "nextPage": page, "totalCount": 0}})

    async def homepage(self): return await self._r({"ok": True})
    async def hot(self): return await self._r({"movies": [], "tv_series": []})
    async def popular_searches(self): return await self._r([])
    async def suggestions(self, q, limit): return await self._r({"items": [], "keyword": q})
    async def details(self, p, s, k): return await self._r({"detail": p})
    async def files(self, s, t, k, se, ep): return await self._r({"downloads": []})

    # ---- streaming / downloads: shaped exactly like Upstream.media_options() output ----
    media = None
    calls: list = []

    async def media_options(self, subject_id, title, kind, season, episode, ttl=120):
        self.calls.append((subject_id, title, kind, season, episode))
        if self.fail:
            raise self.fail
        return self.media if self.media is not None else sample_media(title, kind, season, episode)

    async def episodes(self, detail_path, subject_id):
        return await self._r({"title": "Show", "subjectId": subject_id, "totalSeasons": 1,
                              "seasons": [{"season": 1, "episodeCount": 2, "episodes": [{"episode": 1, "resolutions": [480, 720]}, {"episode": 2, "resolutions": [720]}]}]})


def sample_media(title="Avatar", kind="movies", season=0, episode=0, **over):
    d = {"title": title, "year": 2009, "subjectId": "1" * 18, "type": kind, "season": season, "episode": episode,
         "downloads": [{"id": "d1", "url": "https://cdn.example.com/v/480.mp4?expires=2000000000", "resolution": 480, "size": 500_000_000},
                       {"id": "d2", "url": "https://cdn.example.com/v/720.mp4", "resolution": 720, "size": 1_200_000_000},
                       {"id": "d3", "url": "https://cdn.example.com/v/1080.mkv", "resolution": 1080, "size": 3_000_000_000}],
         "captions": [{"id": "c1", "lan": "en", "lanName": "English", "url": "https://cdn.example.com/s/en.srt", "size": 1000, "delay": 0}],
         "streams": [{"id": "s1", "url": "https://cdn.example.com/s/720.m3u8", "resolutions": 720, "size": 1_000_000_000, "duration": 6000, "codecName": "h264", "format": "HLS"}],
         "adaptive": {"hls": [{"url": "https://cdn.example.com/s/master.m3u8"}], "dash": []}, "limited": False, "limitedCode": "", "hasResource": True,
         "downloadAvailable": True, "streamAvailable": True}
    d.update(over)
    return d


class FakeFlw:
    """Stands in for the Flutterwave REST API. `resp[tx_ref]` is the JSON the verify endpoint would return."""

    def __init__(self):
        self.resp, self.created, self.down = {}, [], False

    async def create_payment(self, payload):
        if self.down:
            raise FlwError("down", unavailable=True)
        self.created.append(payload)
        return "https://checkout.example/pay/" + payload["tx_ref"]

    async def verify(self, tx_ref, transaction_id=None):
        if self.down:
            raise FlwError("down", unavailable=True)
        return self.resp.get(tx_ref, {"status": "error", "message": "No transaction was found for this id"})


class FakeMailer:
    def __init__(self, available=True):
        self.sent, self._available = [], available

    def available(self):
        return self._available

    def send(self, to, subject, text):
        self.sent.append((to, subject, text))
        return True


def paid(ref, amount=9, currency="USD", id_=1001, email="alice@example.com", status="successful", tx_ref=None):
    return {"status": "success", "data": {"id": id_, "tx_ref": tx_ref or ref, "amount": amount, "currency": currency, "status": status, "customer": {"email": email}}}


def make_settings(**kw):
    base = dict(store_backend="memory", github_client_id="test-client-id", github_client_secret="test-client-secret", _public_base_url="https://api.example.test",
                admin_github_ids=["1"], settings_encryption_key="")
    base.update(kw)
    return Settings(**base)


OK_TESTER = lambda cfg: (True, "ok")  # noqa: E731


def make_state(store=None, env=None, testers=None, enable=None, **kw):
    """Fully mocked application state. `env` supplies integration CREDENTIALS only (configured != enabled).
    `enable` lists integrations an admin has explicitly validated+enabled. Default (env=None): Flutterwave credentials present AND enabled,
    so billing tests run; pass env={...} to get credentials with NOTHING enabled."""
    settings = make_settings(**kw)
    if store is None:
        store = SQLStore("sqlite", os.path.join(tempfile.mkdtemp(), "t.db")) if os.getenv("TEST_STORE") == "sqlite" else MemoryStore()
    st = AppState(settings=settings, store=store, upstream=FakeUpstream(), github=FakeGitHub(settings), flw_override=FakeFlw(), mailer=FakeMailer())
    enable = (["flutterwave"] if env is None else []) if enable is None else list(enable)
    st.integrations = IntegrationManager(settings, lambda: st.store, env=dict(FLW_ENV if env is None else env), testers={**{k: OK_TESTER for k in enable}, **(testers or {})})
    for key in enable:
        st.integrations.set_enabled(key, True, "test-setup")  # the same validated admin action the UI uses
    _CUR["state"] = st
    return st


def auth(tok):
    """Headers (session cookie + CSRF token) for a test persona, creating the user and session directly in the current state's store."""
    st = _CUR["state"]
    cache = _SESS.setdefault(id(st), {})
    if tok not in PERSONAS:
        return {}
    if tok not in cache:
        uid, email, gid, glogin, extra = PERSONAS[tok]
        if st.store.get("users", uid) is None:
            st.store.set("users", uid, {"uid": uid, "email": email, "emailLower": email, "displayName": uid.title(), "status": "active", "planId": "free", "planSource": "default",
                                        "createdAt": 1.0, "identities": [{"provider": "github", "id": gid, "login": glogin}], **extra})
            st.store.set("identities", f"gh_{gid}", {"uid": uid, "login": glogin, "linkedAt": 1.0})
        import time
        token, csrf = create_session(st.store, st.settings, uid, time.time(), "1.2.3.xxx", "desktop/PC")
        cache[tok] = {"Cookie": f"{cookie_name(st.settings)}={token}", "X-CSRF-Token": csrf}
    return cache[tok]


@pytest.fixture
def app_state():
    return make_state()


@pytest.fixture
def client(app_state):
    return TestClient(create_app(app_state))


@pytest.fixture
def login(client):
    def _login(tok, headers=None):
        r = client.get("/api/console/me", headers={**auth(tok), **(headers or {})})
        assert r.status_code == 200, r.text
        return r.json()["data"]
    return _login


@pytest.fixture
def make_key(client, login):
    def _mk(tok="tok-alice", label="k", **body):
        login(tok)
        r = client.post("/api/console/keys", json={"label": label, **body}, headers=auth(tok))
        assert r.status_code == 201, r.text
        return r.json()["data"]
    return _mk

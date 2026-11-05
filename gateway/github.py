"""GitHub OAuth client (authorization-code flow). The client secret is used ONLY here, server-side. The access token is used for two
read calls to verify the identity and is then discarded; it is never stored or logged."""
from __future__ import annotations

import httpx

AUTHORIZE = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"
API = "https://api.github.com"
SCOPE = "read:user user:email"


class GitHubError(Exception):
    pass


class GitHubClient:
    def __init__(self, settings, transport: httpx.AsyncBaseTransport | None = None):
        self.s, self.transport = settings, transport

    def redirect_uri(self) -> str:
        return f"{self.s.public_base_url}/auth/github/callback"

    async def _client(self):
        return httpx.AsyncClient(timeout=10, transport=self.transport, headers={"User-Agent": "nex-movie-api", "Accept": "application/vnd.github+json"})

    async def exchange_code(self, code: str) -> str:
        try:
            async with await self._client() as c:
                r = await c.post(TOKEN_URL, headers={"Accept": "application/json"}, data={
                    "client_id": self.s.github_client_id, "client_secret": self.s.github_client_secret, "code": code, "redirect_uri": self.redirect_uri()})
            j = r.json()
        except (httpx.HTTPError, ValueError):
            raise GitHubError("Could not reach GitHub.")
        if r.status_code != 200 or j.get("error") or not j.get("access_token"):
            raise GitHubError("GitHub rejected the authorization code.")
        return j["access_token"]

    async def fetch_profile(self, token: str) -> dict:
        h = {"Authorization": f"Bearer {token}"}
        try:
            async with await self._client() as c:
                u = await c.get(f"{API}/user", headers=h)
                if u.status_code != 200:
                    raise GitHubError("Could not verify the GitHub account.")
                prof = u.json()
                e = await c.get(f"{API}/user/emails", headers=h)
                emails = e.json() if e.status_code == 200 else []
        except (httpx.HTTPError, ValueError):
            raise GitHubError("Could not reach GitHub.")
        if not isinstance(prof.get("id"), int) or not prof.get("login"):
            raise GitHubError("Unexpected GitHub response.")
        verified = [m for m in emails if isinstance(m, dict) and m.get("verified") and m.get("email")]
        primary = next((m for m in verified if m.get("primary")), verified[0] if verified else None)
        return {"id": str(prof["id"]), "login": prof["login"], "name": prof.get("name") or prof["login"], "avatar": prof.get("avatar_url"),
                "email": primary["email"] if primary else None}  # only a VERIFIED email is ever accepted

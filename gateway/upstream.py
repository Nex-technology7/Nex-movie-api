"""Async adapters around the REAL moviebox_api classes (the Python port of the MovieBox provider logic). Nothing is fabricated:
every value returned is what the provider supplied. Catalogue answers are cached briefly (TTLCache, single-flight); stream/download
URLs are never cached beyond `media_cache_seconds`, because the provider issues temporary links.

Media lookups need only `subject_id` plus either the provider `detail_path` (preferred, no search round-trip) or a `title` (resolved
through the provider's search, as in earlier versions)."""
from __future__ import annotations

import asyncio
import re
import time
from collections import OrderedDict

import httpx
from pydantic import ValidationError

from moviebox_api.exceptions import EmptyResponseError, UnsuccessfulResponseError, ZeroSearchResultsError

SUBJECT_TYPES = {"all": 0, "movies": 1, "tv_series": 2, "music": 6}
DETAIL_PATH_RE = re.compile(r"^[A-Za-z0-9_\-]{1,200}$")
SUBJECT_ID_RE = re.compile(r"^\d{17,25}$")


class UpstreamError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


class Upstream:
    """Holds one lazily-created moviebox Session (its httpx client pools connections) and passive health observations."""

    def __init__(self, timeout: float = 20.0, cache=None, catalogue_ttl: float = 300.0):
        self.timeout, self.cache, self.ttl = timeout, cache, catalogue_ttl
        self._session = None
        self.last_ok: float | None = None
        self.last_error: float | None = None
        self.calls_ok = self.calls_err = 0
        self.latency_ms: float | None = None      # exponential moving average of upstream call time
        self.last_error_code: str | None = None
        self._probe: tuple[float, list] | None = None

    # ------------------------------------------------------------------ plumbing
    def session(self):
        if self._session is None:
            from moviebox_api import Session

            self._session = Session()
        return self._session

    def health(self) -> str:
        if self.last_ok is None and self.last_error is None:
            return "unknown"
        if self.last_error and (self.last_ok is None or self.last_error > self.last_ok) and time.time() - self.last_error < 300:
            return "degraded"
        return "operational"

    def stats(self) -> dict:
        return {"status": self.health(), "okCalls": self.calls_ok, "failedCalls": self.calls_err, "avgLatencyMs": round(self.latency_ms, 1) if self.latency_ms else None,
                "lastOkAt": self.last_ok, "lastErrorAt": self.last_error, "lastErrorCode": self.last_error_code}

    def _ok(self, started: float):
        self.last_ok, self.calls_ok = time.time(), self.calls_ok + 1
        ms = (time.perf_counter() - started) * 1000
        self.latency_ms = ms if self.latency_ms is None else self.latency_ms * 0.8 + ms * 0.2

    def _err(self, code: str):
        self.last_error, self.calls_err, self.last_error_code = time.time(), self.calls_err + 1, code

    async def _call(self, coro):
        t0 = time.perf_counter()
        try:
            result = await asyncio.wait_for(coro, timeout=self.timeout)
            self._ok(t0)
            return result
        except ZeroSearchResultsError:
            self._ok(t0)
            return None
        except asyncio.TimeoutError:
            self._err("upstream_timeout")
            raise UpstreamError(504, "upstream_timeout", "The upstream provider timed out.")
        except (UnsuccessfulResponseError, EmptyResponseError):
            self._err("upstream_unavailable")
            raise UpstreamError(502, "upstream_unavailable", "The upstream provider returned an unusable response.")
        except httpx.HTTPError:
            self._err("upstream_unavailable")
            raise UpstreamError(502, "upstream_unavailable", "The upstream provider could not be reached.")
        except (ValidationError, KeyError, TypeError, ValueError):
            self._err("upstream_schema_changed")
            raise UpstreamError(502, "upstream_schema_changed", "The upstream response format changed unexpectedly.")

    async def _cached(self, key, loader, ttl: float | None = None):
        if self.cache is None:
            return await loader()
        return await self.cache.get_or_load(key, self.ttl if ttl is None else ttl, loader)

    @staticmethod
    def _dump(model):
        return model.model_dump(mode="json")

    @staticmethod
    def _check_ids(detail_path: str | None, subject_id: str):
        if not SUBJECT_ID_RE.match(subject_id or "") or (detail_path is not None and not DETAIL_PATH_RE.match(detail_path)):
            raise UpstreamError(422, "invalid_identifier", "detail_path or subject_id has an invalid format.")

    # ------------------------------------------------------------------ discovery & search
    async def search(self, q: str, subject_type: str, page: int, per_page: int):
        async def load():
            from moviebox_api import Search, SubjectType

            s = Search(self.session(), q, SubjectType(SUBJECT_TYPES[subject_type]), page=page, per_page=per_page)
            m = await self._call(s.get_content_model())
            if m is None:
                return {"items": [], "pager": {"page": page, "perPage": per_page, "hasMore": False, "nextPage": page, "totalCount": 0}}
            return {"items": [self._dump(i) for i in m.items], "pager": self._dump(m.pager)}
        return await self._cached(("search", q.lower(), subject_type, page, per_page), load)

    async def trending(self, page: int, per_page: int):
        async def load():
            from moviebox_api import Trending

            m = await self._call(Trending(self.session(), page=page, per_page=per_page).get_content_model())
            return {"items": [self._dump(i) for i in m.items], "pager": self._dump(m.pager)}
        return await self._cached(("trending", page, per_page), load)

    async def homepage(self):
        async def load():
            from moviebox_api import Homepage

            return await self._call(Homepage(self.session()).get_content())
        return await self._cached(("homepage",), load)

    async def hot(self):
        async def load():
            from moviebox_api import HotMoviesAndTVSeries

            m = await self._call(HotMoviesAndTVSeries(self.session()).get_content_model())
            return {"movies": [self._dump(i) for i in m.movies], "tv_series": [self._dump(i) for i in m.tv_series]}
        return await self._cached(("hot",), load)

    async def popular_searches(self):
        async def load():
            from moviebox_api import PopularSearch

            items = await self._call(PopularSearch(self.session()).get_content_model())
            return [self._dump(i) for i in items]
        return await self._cached(("popular",), load)

    async def suggestions(self, q: str, limit: int):
        async def load():
            from moviebox_api import SearchSuggestion

            m = await self._call(SearchSuggestion(self.session(), per_page=limit).get_content_model(q))
            return self._dump(m)
        return await self._cached(("suggest", q.lower(), limit), load, ttl=min(self.ttl, 120))

    async def recommendations(self, subject_id: str, page: int, per_page: int):
        """Titles the provider recommends alongside one title. Needs only the subject id."""
        self._check_ids(None, subject_id)

        async def load():
            from moviebox_api.core import Recommend
            from moviebox_api.models import SearchResultsModel

            async def go():
                content = await self.session().get_with_cookies_from_api(url=Recommend._url, params={"page": page, "subjectId": subject_id, "perPage": per_page})
                items = content.get("items") or []
                content["pager"] = {"hasMore": bool(items), "nextPage": page + 1, "page": page, "perPage": per_page, "totalCount": 0}  # provider sends no pager
                return SearchResultsModel(**content)
            m = await self._call(go())
            return {"items": [self._dump(i) for i in m.items], "pager": self._dump(m.pager)}
        return await self._cached(("rec", subject_id, page, per_page), load)

    # ------------------------------------------------------------------ details & episodes
    async def details(self, detail_path: str, subject_id: str, kind: str):
        self._check_ids(detail_path, subject_id)

        async def load():
            from moviebox_api import MovieDetails, TVSeriesDetails

            cls = TVSeriesDetails if kind == "tv_series" else MovieDetails
            return self._dump(await self._call(cls(f"/detail/{detail_path}?id={subject_id}", self.session()).get_content_model()))
        return await self._cached(("details", kind, detail_path, subject_id), load)

    async def episodes(self, detail_path: str, subject_id: str):
        """Seasons/episodes straight from the provider's details page. Per-episode resolutions are those the provider lists."""
        self._check_ids(detail_path, subject_id)

        async def load():
            from moviebox_api import TVSeriesDetails

            model = await self._call(TVSeriesDetails(f"/detail/{detail_path}?id={subject_id}", self.session()).get_content_model())
            res = model.resData
            seasons = []
            for se in res.resource.seasons:
                by_ep: dict[int, list[int]] = {}
                for r in se.resolutions:
                    by_ep.setdefault(r.epNum, []).append(int(r.resolution))
                seasons.append({"season": se.se, "episodeCount": se.maxEp, "episodes": [{"episode": n, "resolutions": sorted(by_ep.get(n, []))} for n in range(1, se.maxEp + 1)]})
            return {"title": res.subject.title, "subjectId": subject_id, "seasons": seasons, "totalSeasons": len(seasons)}
        return await self._cached(("episodes", detail_path, subject_id), load)

    # ------------------------------------------------------------------ media (never cached beyond a few seconds)
    async def resolve_item(self, subject_id: str, title: str | None, kind: str, detail_path: str | None = None, ttl: float = 60):
        """The library wants a SearchResultsItem, but only reads `subjectId` and `detailPath` from it. With a detail_path no network
        call is needed; otherwise the title is resolved through the provider's search and the match is verified by subject id."""
        from moviebox_api import Search, SubjectType
        from moviebox_api.models import SearchResultsItem

        self._check_ids(detail_path, subject_id)
        if detail_path:
            item = SearchResultsItem.model_construct(subjectId=subject_id, detailPath=detail_path, title=title or detail_path.rsplit("-", 1)[0].replace("-", " ").title(), releaseDate=None)
            return item
        if not title:
            raise UpstreamError(422, "title_or_detail_path_required", "Send detail_path (preferred) or title together with subject_id.")
        cache = self.__dict__.setdefault("_items", OrderedDict())
        k = (subject_id, kind)
        hit = cache.get(k)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        st = SubjectType.TV_SERIES if kind == "tv_series" else SubjectType.MOVIES
        found = await self._call(Search(self.session(), title, st, per_page=24).get_content_model())
        item = next((i for i in (found.items if found else []) if i.subjectId == subject_id), None)
        if item is None:
            raise UpstreamError(404, "title_not_found", "No search result matched that subject_id and title. Check both values (use /search first) or send detail_path.")
        cache[k] = (time.time(), item)
        while len(cache) > 500:
            cache.popitem(last=False)
        return item

    async def media_options(self, subject_id: str, title: str | None, kind: str, season: int, episode: int, detail_path: str | None = None, ttl: float = 60) -> dict:
        """Genuine provider files for one title/episode: downloadable files + captions and stream files. Nothing is synthesised."""
        from moviebox_api import DownloadableMovieFilesDetail, DownloadableTVSeriesFilesDetail
        from moviebox_api.stream import StreamFilesDetail

        item = await self.resolve_item(subject_id, title, kind, detail_path, ttl)

        class _Stream(StreamFilesDetail):  # upstream class never implements the abstract get_content_model, so it cannot be instantiated as shipped
            async def get_content_model(self, season: int, episode: int):
                return await self.get_modelled_content(season, episode)

        async def dl():
            d = DownloadableTVSeriesFilesDetail(self.session(), item) if kind == "tv_series" else DownloadableMovieFilesDetail(self.session(), item)
            return await (d.get_content_model(season, episode) if kind == "tv_series" else d.get_content_model())

        r_dl, r_st = await asyncio.gather(self._call(dl()), self._call(_Stream(self.session(), item).get_content_model(season, episode)), return_exceptions=True)
        if isinstance(r_dl, BaseException) and isinstance(r_st, BaseException):
            raise r_dl if isinstance(r_dl, UpstreamError) else UpstreamError(502, "upstream_unavailable", "The upstream provider returned an unusable response.")
        dl_m = None if isinstance(r_dl, BaseException) else r_dl
        st_m = None if isinstance(r_st, BaseException) else r_st   # one side failing must not hide the other
        year = getattr(getattr(item, "releaseDate", None), "year", None)
        d = self._dump(dl_m) if dl_m is not None else {"downloads": [], "captions": []}
        s = self._dump(st_m) if st_m is not None else {"streams": [], "hls": [], "dash": []}
        return {"title": item.title, "year": year, "subjectId": subject_id, "type": kind, "season": season, "episode": episode,
                "downloads": d.get("downloads", []), "captions": d.get("captions", []), "streams": s.get("streams", []),
                "adaptive": {"hls": s.get("hls") or [], "dash": s.get("dash") or []},
                "limited": bool((d.get("limited") if dl_m is not None else False) or (s.get("limited") if st_m is not None else False)),
                "limitedCode": d.get("limitedCode") or "", "hasResource": bool((d.get("hasResource") if dl_m is not None else True) and (s.get("hasResource", True) if st_m is not None else True)),
                "downloadAvailable": dl_m is not None, "streamAvailable": st_m is not None}

    async def files(self, subject_id: str, title: str | None, kind: str, season: int, episode: int, detail_path: str | None = None):
        """Raw provider file metadata for one title/episode (kept for backward compatibility)."""
        from moviebox_api import DownloadableMovieFilesDetail, DownloadableTVSeriesFilesDetail

        item = await self.resolve_item(subject_id, title, kind, detail_path)
        if kind == "tv_series":
            m = await self._call(DownloadableTVSeriesFilesDetail(self.session(), item).get_content_model(season, episode))
        else:
            m = await self._call(DownloadableMovieFilesDetail(self.session(), item).get_content_model())
        return self._dump(m)

    # ------------------------------------------------------------------ provider mirrors
    async def probe_mirrors(self, force: bool = False) -> list[dict]:
        """HEAD each known provider host and report reachability + latency (cached 30 s). Read-only; it does not alter which host is used."""
        if not force and self._probe and time.time() - self._probe[0] < 30:
            return self._probe[1]
        from moviebox_api.constants import MIRROR_HOSTS, SELECTED_HOST

        async def one(client, host):
            t0 = time.perf_counter()
            try:
                r = await client.head(f"https://{host}/")
                return {"host": host, "reachable": r.status_code < 500, "statusCode": r.status_code, "latencyMs": round((time.perf_counter() - t0) * 1000), "selected": host == SELECTED_HOST}
            except httpx.HTTPError as e:
                return {"host": host, "reachable": False, "statusCode": None, "latencyMs": round((time.perf_counter() - t0) * 1000), "selected": host == SELECTED_HOST, "error": type(e).__name__}
        async with httpx.AsyncClient(timeout=5.0, follow_redirects=False, headers={"User-Agent": "nex-movie-api/3 health-probe"}) as c:
            res = await asyncio.gather(*(one(c, h) for h in MIRROR_HOSTS))
        res = sorted(res, key=lambda p: (not p["reachable"], p["latencyMs"]))
        self._probe = (time.time(), res)
        return res

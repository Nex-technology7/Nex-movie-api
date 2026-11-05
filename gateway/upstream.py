"""Adapters around the REAL moviebox_api classes. Only capabilities verified in the source audit are exposed:
Search, Trending, Homepage, HotMoviesAndTVSeries, PopularSearch, SearchSuggestion, MovieDetails/TVSeriesDetails,
DownloadableMovieFilesDetail/DownloadableTVSeriesFilesDetail (metadata only, nothing is downloaded server-side).
Streaming (`moviebox_api.stream`) is NOT exposed: it is not exported and its class cannot be instantiated."""
from __future__ import annotations

import asyncio
import re
import time
from collections import OrderedDict

import httpx
from pydantic import ValidationError

from moviebox_api.exceptions import (
    EmptyResponseError,
    UnsuccessfulResponseError,
    ZeroSearchResultsError,
)

SUBJECT_TYPES = {"all": 0, "movies": 1, "tv_series": 2, "music": 6}
DETAIL_PATH_RE = re.compile(r"^[A-Za-z0-9_\-]{1,200}$")
SUBJECT_ID_RE = re.compile(r"^\d{17,25}$")


class UpstreamError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


class Upstream:
    """Holds one lazily-created moviebox Session and passive health observations."""

    def __init__(self, timeout: float = 20.0):
        self.timeout = timeout
        self._session = None
        self.last_ok: float | None = None
        self.last_error: float | None = None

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

    async def _call(self, coro):
        try:
            result = await asyncio.wait_for(coro, timeout=self.timeout)
            self.last_ok = time.time()
            return result
        except ZeroSearchResultsError:
            self.last_ok = time.time()
            return None
        except asyncio.TimeoutError:
            self.last_error = time.time()
            raise UpstreamError(504, "upstream_timeout", "The upstream provider timed out.")
        except (UnsuccessfulResponseError, EmptyResponseError):
            self.last_error = time.time()
            raise UpstreamError(502, "upstream_unavailable", "The upstream provider returned an unusable response.")
        except httpx.HTTPError:
            self.last_error = time.time()
            raise UpstreamError(502, "upstream_unavailable", "The upstream provider could not be reached.")
        except (ValidationError, KeyError, TypeError, ValueError):
            self.last_error = time.time()
            raise UpstreamError(502, "upstream_schema_changed", "The upstream response format changed unexpectedly.")

    @staticmethod
    def _dump(model):
        return model.model_dump(mode="json")

    async def search(self, q: str, subject_type: str, page: int, per_page: int):
        from moviebox_api import Search, SubjectType

        s = Search(self.session(), q, SubjectType(SUBJECT_TYPES[subject_type]), page=page, per_page=per_page)
        m = await self._call(s.get_content_model())
        if m is None:
            return {"items": [], "pager": {"page": page, "perPage": per_page, "hasMore": False, "nextPage": page, "totalCount": 0}}
        return {"items": [self._dump(i) for i in m.items], "pager": self._dump(m.pager)}

    async def trending(self, page: int, per_page: int):
        from moviebox_api import Trending

        m = await self._call(Trending(self.session(), page=page, per_page=per_page).get_content_model())
        return {"items": [self._dump(i) for i in m.items], "pager": self._dump(m.pager)}

    async def homepage(self):
        from moviebox_api import Homepage

        return await self._call(Homepage(self.session()).get_content())

    async def hot(self):
        from moviebox_api import HotMoviesAndTVSeries

        m = await self._call(HotMoviesAndTVSeries(self.session()).get_content_model())
        return {"movies": [self._dump(i) for i in m.movies], "tv_series": [self._dump(i) for i in m.tv_series]}

    async def popular_searches(self):
        from moviebox_api import PopularSearch

        items = await self._call(PopularSearch(self.session()).get_content_model())
        return [self._dump(i) for i in items]

    async def suggestions(self, q: str, limit: int):
        from moviebox_api import SearchSuggestion

        m = await self._call(SearchSuggestion(self.session(), per_page=limit).get_content_model(q))
        return self._dump(m)

    async def details(self, detail_path: str, subject_id: str, kind: str):
        from moviebox_api import MovieDetails, TVSeriesDetails

        if not DETAIL_PATH_RE.match(detail_path) or not SUBJECT_ID_RE.match(subject_id):
            raise UpstreamError(422, "invalid_identifier", "detail_path or subject_id has an invalid format.")
        cls = TVSeriesDetails if kind == "tv_series" else MovieDetails
        model = await self._call(cls(f"/detail/{detail_path}?id={subject_id}", self.session()).get_content_model())
        return self._dump(model)

    # ---------------- streaming / downloads (new) ----------------
    async def resolve_item(self, subject_id: str, title: str, kind: str, ttl: int = 120):
        """The library needs a SearchResultsItem. Resolve it via Search (verifying the subject_id) and cache briefly (bounded)."""
        from moviebox_api import Search, SubjectType

        if not SUBJECT_ID_RE.match(subject_id):
            raise UpstreamError(422, "invalid_identifier", "subject_id has an invalid format.")
        cache = self.__dict__.setdefault("_items", OrderedDict())
        k = (subject_id, kind)
        hit = cache.get(k)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        st = SubjectType.TV_SERIES if kind == "tv_series" else SubjectType.MOVIES
        found = await self._call(Search(self.session(), title, st, per_page=24).get_content_model())
        item = next((i for i in (found.items if found else []) if i.subjectId == subject_id), None)
        if item is None:
            raise UpstreamError(404, "title_not_found", "No search result matched that subject_id and title. Check both values (use /search first).")
        cache[k] = (time.time(), item)
        while len(cache) > 500:
            cache.popitem(last=False)
        return item

    async def media_options(self, subject_id: str, title: str, kind: str, season: int, episode: int, ttl: int = 120) -> dict:
        """Genuine provider files for one title/episode: downloadable files + captions (Downloadable*FilesDetail) and stream files
        (the library's StreamFilesDetail, made instantiable below). Nothing is synthesised."""
        from moviebox_api import DownloadableMovieFilesDetail, DownloadableTVSeriesFilesDetail
        from moviebox_api.stream import StreamFilesDetail

        item = await self.resolve_item(subject_id, title, kind, ttl)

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
        st_m = None if isinstance(r_st, BaseException) else r_st   # one side failing must not hide the other (e.g. stream endpoint unavailable)
        year = getattr(getattr(item, "releaseDate", None), "year", None)
        d = self._dump(dl_m) if dl_m is not None else {"downloads": [], "captions": []}
        s = self._dump(st_m) if st_m is not None else {"streams": [], "hls": [], "dash": []}
        return {"title": item.title, "year": year, "subjectId": item.subjectId, "type": kind, "season": season, "episode": episode,
                "downloads": d.get("downloads", []), "captions": d.get("captions", []), "streams": s.get("streams", []),
                "adaptive": {"hls": s.get("hls") or [], "dash": s.get("dash") or []},
                "limited": bool((d.get("limited") if dl_m is not None else False) or (s.get("limited") if st_m is not None else False)),
                "limitedCode": d.get("limitedCode") or "", "hasResource": bool((d.get("hasResource") if dl_m is not None else True) and (s.get("hasResource", True) if st_m is not None else True)),
                "downloadAvailable": dl_m is not None, "streamAvailable": st_m is not None}

    async def episodes(self, detail_path: str, subject_id: str):
        """Seasons/episodes straight from the provider's details page. Per-episode resolutions are those the provider lists."""
        from moviebox_api import TVSeriesDetails

        if not DETAIL_PATH_RE.match(detail_path) or not SUBJECT_ID_RE.match(subject_id):
            raise UpstreamError(422, "invalid_identifier", "detail_path or subject_id has an invalid format.")
        model = await self._call(TVSeriesDetails(f"/detail/{detail_path}?id={subject_id}", self.session()).get_content_model())
        res = model.resData
        seasons = []
        for se in res.resource.seasons:
            by_ep: dict[int, list[int]] = {}
            for r in se.resolutions:
                by_ep.setdefault(r.epNum, []).append(int(r.resolution))
            seasons.append({"season": se.se, "episodeCount": se.maxEp, "episodes": [{"episode": n, "resolutions": sorted(by_ep.get(n, []))} for n in range(1, se.maxEp + 1)]})
        return {"title": res.subject.title, "subjectId": subject_id, "seasons": seasons, "totalSeasons": len(seasons)}

    async def files(self, subject_id: str, title: str, kind: str, season: int, episode: int):
        """Resolve the item through Search (the library needs a SearchResultsItem) then fetch file metadata."""
        from moviebox_api import DownloadableMovieFilesDetail, DownloadableTVSeriesFilesDetail, Search, SubjectType

        if not SUBJECT_ID_RE.match(subject_id):
            raise UpstreamError(422, "invalid_identifier", "subject_id has an invalid format.")
        st = SubjectType.TV_SERIES if kind == "tv_series" else SubjectType.MOVIES
        found = await self._call(Search(self.session(), title, st, per_page=24).get_content_model())
        item = next((i for i in (found.items if found else []) if i.subjectId == subject_id), None)
        if item is None:
            raise UpstreamError(404, "title_not_found", "No search result matched that subject_id and title.")
        if kind == "tv_series":
            m = await self._call(DownloadableTVSeriesFilesDetail(self.session(), item).get_content_model(season, episode))
        else:
            m = await self._call(DownloadableMovieFilesDetail(self.session(), item).get_content_model())
        return self._dump(m)

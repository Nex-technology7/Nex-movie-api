"""Single source of truth for the public API documentation, the playground and the documentation-sync test.
tests/gateway/test_catalog.py asserts that every endpoint documented here is a real route and that every /api/v1 route is documented.
Example RESPONSES are abbreviated illustrations of the real response shape; identifiers and URLs in them are placeholders."""
from __future__ import annotations

SID, DP = "2518237873669820192", "example-movie-AbCdEf1234"
CATEGORIES = [("discovery", "Discovery", "Homepage, hot and trending titles, popular searches."), ("search", "Search", "Find titles by keyword, with suggestions."),
              ("movies", "Movies", "Everything movie-specific."), ("series", "TV Series", "Everything series-specific."),
              ("details", "Details", "Cast, genres, ratings, artwork and descriptions."), ("episodes", "Episodes", "Seasons, episodes and per-episode resolutions."),
              ("media", "Media", "Provider media files and metadata."), ("streaming", "Streaming", "Playable stream URLs with quality selection."),
              ("downloads", "Downloads", "Downloadable files with quality selection and optional relay."), ("qualities", "Qualities", "Every resolution and format on offer."),
              ("subtitles", "Subtitles", "Caption files in every language the provider lists."), ("recommendations", "Recommendations", "Related titles."),
              ("account", "Account", "Usage statistics for your own key and provider health.")]

_Q = lambda n, d, ex, req=False, t="string", default=None, enum=None: {"name": n, "in": "query", "required": req, "type": t, "description": d, "example": ex, "default": default, "enum": enum}
SUBJECT = _Q("subject_id", "Provider subject id (from search results).", SID, True)
DETAIL = _Q("detail_path", "Provider detailPath (from search results). Preferred: no extra lookup.", DP)
TITLE = _Q("title", "Exact title, used to resolve the item when detail_path is not sent.", "Example Movie")
SEASON = _Q("season", "Season number (series only).", 1, True, "integer")
EPISODE = _Q("episode", "Episode number (series only).", 1, True, "integer")
QUALITY = _Q("quality", "360p, 480p, 720p, 1080p, 2160p (also 4k/hd/sd), best, worst or auto. Only resolutions the provider actually offers are accepted.", "720p", False, "string", "best")
MODE = _Q("mode", "json = JSON with the direct URL; redirect = 302 to the provider URL; proxy = this server relays the bytes (Range supported).", "json", False, "string", "json", ["json", "redirect", "proxy"])
FNAME = _Q("filename", "Download file name override (sanitised).", "my-movie")
PAGE = _Q("page", "Page number.", 1, False, "integer", 1)
PER = lambda d=24: _Q("per_page", "Items per page (1-50).", d, False, "integer", d)
QSTR = _Q("q", "Search keyword.", "avatar", True)

ITEM = {"subjectId": SID, "subjectType": 1, "title": "Example Movie", "description": "Synopsis supplied by the provider.", "releaseDate": "2024-05-01", "duration": 7200,
        "genre": ["Action", "Adventure"], "cover": {"url": "https://example-cdn.invalid/cover.jpg", "width": 600, "height": 900}, "countryName": "United States",
        "imdbRatingValue": 7.8, "detailPath": DP, "hasResource": True}
PAGER = {"page": 1, "perPage": 24, "hasMore": True, "nextPage": 2, "totalCount": 120}
ENV = lambda data, pagination=None: {"success": True, "data": data, "meta": {"requestId": "9f3c2a71d0b44e1a", **({"pagination": pagination} if pagination else {})}}
QUAL = {"title": "Example Movie", "type": "movies", "season": None, "episode": None,
        "qualities": [{"quality": "1080p", "resolution": 1080, "name": "Full HD", "streamable": True, "downloadable": True, "stream": {"format": "mp4", "sizeBytes": 2147483648, "size": "2.00 GB"}, "download": {"format": "mp4", "sizeBytes": 2147483648, "size": "2.00 GB"}},
                      {"quality": "720p", "resolution": 720, "name": "HD", "streamable": True, "downloadable": True}],
        "subtitles": [{"language": "en", "name": "English"}], "streamAvailable": True, "downloadAvailable": True}
DELIVER = {"quality": "720p", "resolution": 720, "format": "mp4", "mime": "video/mp4", "title": "Example Movie", "year": 2024, "type": "movies", "url": "https://example-cdn.invalid/video.mp4?sign=...",
           "delivery": "direct", "autoSelected": False, "requestedQuality": "720p", "expiresAt": None, "subtitles": [{"language": "en", "name": "English", "format": "srt", "url": "https://example-cdn.invalid/en.srt"}],
           "availableQualities": [{"quality": "1080p", "format": "mp4", "size": "2.00 GB"}, {"quality": "720p", "format": "mp4", "size": "1.10 GB"}]}
SUBS = {"title": "Example Movie", "type": "movies", "subtitles": [{"id": "1", "language": "en", "name": "English", "format": "srt", "url": "https://example-cdn.invalid/en.srt", "sizeBytes": 90210, "delayMs": 0}]}
DETAIL_RESP = {"resData": {"subject": ITEM, "stars": [{"name": "Actor Name", "character": "Role", "avatarUrl": "https://example-cdn.invalid/a.jpg"}], "metadata": {"title": "Example Movie"}, "resource": {"seasons": []}}}
EPS = {"title": "Example Series", "subjectId": SID, "totalSeasons": 1, "seasons": [{"season": 1, "episodeCount": 2, "episodes": [{"episode": 1, "resolutions": [480, 720, 1080]}, {"episode": 2, "resolutions": [480, 720]}]}]}

E_AUTH = ["missing_api_key", "invalid_api_key", "account_inactive"]
E_UP = ["upstream_timeout", "upstream_unavailable", "upstream_schema_changed"]
E_ID = ["invalid_identifier", "title_or_detail_path_required", "title_not_found"]
E_MEDIA = ["media_unavailable", "media_restricted", "quality_unavailable", "invalid_quality", "source_expired", "season_episode_required"]
SERIES_MEDIA = [SUBJECT, DETAIL, TITLE, SEASON, EPISODE]
MOVIE_MEDIA = [SUBJECT, DETAIL, TITLE]


def E(path, cats, summary, params, response, errors=(), example=None, method="GET", notes=None):
    ex = example if example is not None else {p["name"]: p["example"] for p in params if p["required"]}
    return {"method": method, "path": f"/api/v1{path}", "categories": cats, "summary": summary, "auth": "X-API-Key or Bearer", "params": params, "example": ex,
            "response": response, "errors": [*E_AUTH, *errors], "notes": notes}


ENDPOINTS = [
    E("/homepage", ["discovery"], "Homepage content: banners, curated lists and platform sections as supplied by the provider.", [], ENV({"operatingList": [{"type": "SUBJECTS_MOVIE", "title": "Trending Now", "subjects": [ITEM]}]}), E_UP),
    E("/hot", ["discovery", "movies", "series"], "Hot movies and hot TV series.", [], ENV({"movies": [ITEM], "tv_series": [{**ITEM, "subjectType": 2, "title": "Example Series"}]}), E_UP),
    E("/trending", ["discovery"], "Trending titles (movies and series).", [PAGE, PER(18)], ENV([ITEM], PAGER), E_UP, example={"page": 0, "per_page": 18}),
    E("/popular-searches", ["discovery", "search"], "What people are searching for right now.", [], ENV([{"title": "Example Movie"}]), E_UP),
    E("/suggestions", ["search"], "Autocomplete suggestions for a keyword.", [QSTR, _Q("limit", "Max suggestions (1-25).", 10, False, "integer", 10)], ENV({"keyword": "ava", "items": [{"title": "Example Movie"}]}), E_UP),
    E("/search", ["search", "movies", "series"], "Search movies, TV series or music.", [QSTR, _Q("type", "Result type.", "all", False, "string", "all", ["all", "movies", "tv_series", "music"]), PAGE, PER()], ENV([ITEM], PAGER), E_UP),
    E("/movie/search", ["search", "movies"], "Search movies only.", [QSTR, PAGE, PER()], ENV([ITEM], PAGER), E_UP),
    E("/series/search", ["search", "series"], "Search TV series only.", [QSTR, PAGE, PER()], ENV([{**ITEM, "subjectType": 2, "title": "Example Series"}], PAGER), E_UP),
    E("/titles/details", ["details"], "Details for one title (movie or series): description, genres, rating, cast, artwork.", [DETAIL | {"required": True}, SUBJECT, _Q("type", "movies or tv_series.", "movies", False, "string", "movies", ["movies", "tv_series"])], ENV(DETAIL_RESP), [*E_UP, "invalid_identifier"]),
    E("/movie/details", ["details", "movies"], "Movie details.", [DETAIL | {"required": True}, SUBJECT], ENV(DETAIL_RESP), [*E_UP, "invalid_identifier"]),
    E("/series/details", ["details", "series"], "TV series details, including seasons as listed by the provider.", [DETAIL | {"required": True}, SUBJECT], ENV(DETAIL_RESP), [*E_UP, "invalid_identifier"]),
    E("/series/episodes", ["episodes", "series"], "Seasons and episodes, with the resolutions the provider lists for each episode.", [DETAIL | {"required": True}, SUBJECT], ENV(EPS), [*E_UP, "invalid_identifier"]),
    E("/recommendations", ["recommendations", "movies", "series"], "Titles the provider recommends alongside a given title.", [SUBJECT, PAGE, PER()], ENV([ITEM], PAGER), [*E_UP, "invalid_identifier"]),
    E("/movie/qualities", ["qualities", "media", "movies"], "Every quality/format the provider offers for a movie, plus subtitle languages.", MOVIE_MEDIA, ENV(QUAL), [*E_UP, *E_ID, *E_MEDIA]),
    E("/series/qualities", ["qualities", "media", "series"], "Every quality/format the provider offers for one episode.", SERIES_MEDIA, ENV({**QUAL, "type": "tv_series", "season": 1, "episode": 1}), [*E_UP, *E_ID, *E_MEDIA]),
    E("/movie/stream", ["streaming", "media", "movies"], "Playable stream for a movie at a chosen quality.", [*MOVIE_MEDIA, QUALITY, MODE, ], ENV(DELIVER), [*E_UP, *E_ID, *E_MEDIA, "proxy_concurrency_limited"],
      notes="With mode=proxy the response is the media bytes (Range supported, resumable). With mode=redirect it is a 302."),
    E("/series/stream", ["streaming", "media", "series"], "Playable stream for one episode at a chosen quality.", [*SERIES_MEDIA, QUALITY, MODE], ENV({**DELIVER, "type": "tv_series", "season": 1, "episode": 1}), [*E_UP, *E_ID, *E_MEDIA, "proxy_concurrency_limited"]),
    E("/movie/download", ["downloads", "media", "movies"], "Download file for a movie at a chosen quality.", [*MOVIE_MEDIA, QUALITY, MODE, FNAME], ENV({**DELIVER, "fileName": "Example Movie (2024) 720p.mp4"}), [*E_UP, *E_ID, *E_MEDIA, "proxy_concurrency_limited"],
      notes="mode=proxy streams the file with Content-Disposition and honours Range, so interrupted downloads can resume (curl -C -)."),
    E("/series/download", ["downloads", "media", "series"], "Download file for one episode at a chosen quality.", [*SERIES_MEDIA, QUALITY, MODE, FNAME], ENV({**DELIVER, "type": "tv_series", "season": 1, "episode": 1, "fileName": "Example Series S01E01 720p.mp4"}), [*E_UP, *E_ID, *E_MEDIA, "proxy_concurrency_limited"]),
    E("/movie/subtitles", ["subtitles", "media", "movies"], "Subtitle files for a movie.", [*MOVIE_MEDIA, _Q("language", "Optional language code filter (e.g. en).", "en")], ENV(SUBS), [*E_UP, *E_ID, *E_MEDIA]),
    E("/series/subtitles", ["subtitles", "media", "series"], "Subtitle files for one episode.", [*SERIES_MEDIA, _Q("language", "Optional language code filter (e.g. en).", "en")], ENV({**SUBS, "type": "tv_series"}), [*E_UP, *E_ID, *E_MEDIA]),
    E("/titles/files", ["media", "qualities"], "Raw provider file metadata (kept for backward compatibility; prefer /qualities).", [SUBJECT, DETAIL, TITLE, _Q("type", "movies or tv_series.", "movies", False, "string", "movies", ["movies", "tv_series"]),
                                                                                                            _Q("season", "Season (series).", 0, False, "integer", 0), _Q("episode", "Episode (series).", 0, False, "integer", 0)], ENV({"downloads": [], "captions": [], "limited": False, "hasResource": True}), [*E_UP, *E_ID]),
    E("/providers/mirrors", ["account"], "Reachability and latency of the provider's known mirror hosts.", [], ENV([{"host": "h5.aoneroom.com", "reachable": True, "statusCode": 200, "latencyMs": 180, "selected": True}]), []),
    E("/usage", ["account"], "Statistics for the key you call with: requests, successes, failures, average latency. No quota: usage is unlimited.", [_Q("days", "Window in days (1-90).", 30, False, "integer", 30)],
      ENV({"keyId": "key_0123456789abcdef", "windowDays": 30, "requests": 412, "successful": 401, "failed": 11, "avgDurationMs": 238.4, "unlimited": True}), []),
]
E_BY_PATH = {e["path"]: e for e in ENDPOINTS}

# Streaming, downloads, qualities, subtitles

Everything comes from the provider via `moviebox_api`; nothing is invented. A title the provider does not offer returns `media_unavailable` /
`media_restricted`. Region, licence or access restrictions are reported, never worked around.

| Need | Endpoint |
|---|---|
| What resolutions/formats exist | `GET /api/v1/movie/qualities`, `/series/qualities` |
| Stream URL | `/movie/stream`, `/series/stream` (`quality`, `mode`) |
| Download URL | `/movie/download`, `/series/download` |
| Subtitles | `/movie/subtitles`, `/series/subtitles` (`language` filter) |

`quality`: `360p 480p 720p 1080p 2160p` (also `4k hd sd`), `best` (default), `worst`. Only qualities the provider lists are accepted;
an unavailable one returns `quality_unavailable` with the available list: it never silently substitutes. There are no plan-based caps.

Identify a title with `subject_id` plus **`detail_path`** (preferred, no extra lookup) or `title`. Series need `season` and `episode`.

`mode`:
- `json` (default): provider URL plus metadata (size, format, subtitles, expiry if stated).
- `redirect`: `302` to the provider URL.
- `proxy`: this server relays the bytes, 64 KiB at a time (never buffered). One `Range` is forwarded, so seeking works and
  interrupted downloads resume (`curl -C -`). `Content-Type/Length/Range/ETag/Last-Modified` and `Accept-Ranges` are preserved.
  If the provider answers 401/403/404/410 the metadata is re-requested once and the same quality retried with the fresh URL;
  if that fails too you get `410 source_expired`. Timeouts → 504, unreachable/odd responses → 502.

Provider URLs are temporary and are never cached beyond `MEDIA_CACHE_SECONDS` (only the title lookup is cached, never the URL).
DRM-protected or access-controlled content is not circumvented.

# Streaming, downloads and quality selection

## What is real, what is not (audit of `moviebox_api`)
| Capability | Source in the library | Notes |
|---|---|---|
| Download files | `Downloadable{Movie,TVSeries}FilesDetail` → `downloads[]` (`url`, `resolution`, `size`, `id`) | direct file URLs; format inferred from the URL extension |
| Subtitles | same call → `captions[]` (`lan`, `lanName`, `url`, `size`, `delay`) | returned as provided |
| Stream files | `StreamFilesDetail` → `streams[]` (`url`, `format`, `resolutions`, `size`, `duration`, `codecName`) plus raw `hls`/`dash` lists | the class is shipped **abstract** (no `get_content_model`) and cannot be instantiated; `Upstream.media_options` subclasses it in the gateway (library untouched). Its TODO says it was never unit-tested upstream. |
| Seasons/episodes | details page → `resource.seasons[]` (`se`, `maxEp`, per-episode `resolutions`) | |
| Frame rate, audio tracks, bitrate (downloads) | **not supplied by the provider** | never returned; `bitrateKbpsEstimate` is size÷duration and only for stream files |
**Not verified:** none of this has been called against the live provider from the authoring sandbox (no network). Provider URLs are short-lived and may be geo/licence-limited; if the provider flags a title `limited` or has no resource the API answers `403 media_restricted` / `404 media_unavailable` — it never works around restrictions.

## Endpoints (`/api/v1`, header `X-API-Key`)
`GET /movie/search` · `/movie/details` · `/movie/qualities` · `/movie/stream` · `/movie/download` · `GET /series/search` · `/series/details` · `/series/episodes` · `/series/qualities` · `/series/stream` · `/series/download`. Existing `/search`, `/titles/details`, `/titles/files`, `/trending`, … are unchanged.
Common parameters: `subject_id`, `title` (resolves the item through search and verifies the id), series: `season`, `episode` (both ≥1, required), `quality` (`best` default, `worst`, `720p`, `1080p`, `4k`, `hd`, …), `mode` (`json` | `redirect` | `proxy`), downloads: optional `filename`.

## Quality rules
* Options = exactly the resolutions the provider returned (360/480/720/1080/1440/2160 when present). `quality=best` = highest **within your plan's `maxResolution`**.
* Missing resolution → `404 quality_unavailable` with `details.available`. Above your plan → `403 quality_restricted` with `details.allowed`. Never silently substituted.
* `stream` and `download` use the same resolution labels (stream falls back to the provider's direct MP4/MKV for resolutions without a stream file).

## Delivery modes
* `json` (default): direct provider URL + metadata (title, fileName, format, mime, resolution, size, expiry **only if the URL itself states one**, subtitles). Zero bandwidth on this server; the provider handles Range/seek/resume.
* `redirect`: `302` to the provider URL.
* `proxy` (optional): streams through this server with HTTP Range (`206`, `Content-Range`), only for URLs the provider returned in the same request; refuses private/loopback targets and unsafe redirects; per-request, per-day and concurrent caps; `410 source_expired` when the provider revokes the URL. **Off by default**: needs the admin switch (Admin → Integrations → Features) **and** plan entitlement `proxy`. Prefer `json`/`redirect` on Render to avoid bandwidth costs.
Server-side saving of files (background download jobs) is **not implemented**.

## Plans and usage
Entitlements `stream`, `download`, `proxy` and `maxResolution` are per plan (defaults: Free stream/480p; Starter +download/720p; Pro 1080p; Business 2160p + proxy entitlement). Every admitted request costs 1 unit; rejected ones (plan/validation/auth) cost nothing; upstream 502/504 are refunded. Logs carry a `category` (search, details, qualities, stream, download, other) shown in Usage and Admin → Analytics; proxied bytes are recorded.

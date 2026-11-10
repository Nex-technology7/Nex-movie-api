# Test report: what was and was NOT verified

This build was produced in a sandbox **without FastAPI, httpx, pydantic, uvicorn, psycopg or pytest installed and with no network**, so the
backend could not be started and the provider could not be contacted. The table is exact about what ran.

| Check | Result |
|---|---|
| Python syntax of every module (`py_compile`) | Passed |
| Static cross-module import/name resolution for `gateway/*` | Passed (only `from . import __version__`, which lives in `__init__`, was flagged by the checker and is defined) |
| Framework-free unit tests (`tests/unit`, 11 tests, stdlib only): key generation/hash/validation, MemoryStore **and** SQLite store CRUD/count/query, statistics aggregation and exact counts, quality selection without plan caps, quality merge, SSRF/Range/category helpers, e-mail-free registration/login/duplicate/weak-password, schema-v3 migration (keys and users preserved, idempotent, purge), TTL cache single-flight, limiter, catalogue shape, no payment/e-mail/Redis code present | **Passed (11/11)** |
| JavaScript syntax of all 11 front-end modules (`node --check`) | Passed |
| Front end rendered in real Chromium against a **UI-only mock** (synthetic numbers, the app's real CSP): 16 pages, desktop 1366px light and phone 390px dark; zero JS errors, zero CSP violations, no horizontal overflow; playground send, endpoint switch, theme switch, key-creation modal and docs verified | Passed (layout and client logic only; says nothing about the backend) |
| Backend startup, DB migration against PostgreSQL, HTTP-level authentication/key/revocation/admin/stat tests, endpoint tests, relay with Range, Docker build, Render deploy | **NOT RUN here.** `tests/gateway/test_free_platform.py` (21 tests) is written for these but has never been executed |
| Any call to the real MovieBox provider (search, details, episodes, qualities, stream, download, subtitles, recommendations, mirrors) | **NOT TESTED**: no network. The new `recommendations` call and the `detail_path` shortcut (`SearchResultsItem.model_construct`) are the least proven parts; the library classes used are otherwise the ones the previous version already used |
| Android browser testing | Not done on a device; only Chromium at phone width with touch emulation |

**Run before going live:** `pip install . -r requirements-gateway.txt && pytest tests/gateway -q && python -m unittest discover -s tests/unit`,
then deploy, register, create a key, and call `/api/v1/search`, `/api/v1/movie/qualities` and `/api/v1/recommendations` once against the real provider.

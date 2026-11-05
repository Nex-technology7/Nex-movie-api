"""Quality selection and normalisation of provider media metadata. Pure functions (no framework, no network).

Rule of this module: NOTHING is invented. Every option comes from a file the provider actually returned; fields the provider does not
supply (frame rate, audio tracks, bitrate for downloads) are omitted. Bitrate for streams is an ESTIMATE (size*8/duration) and is labelled."""
from __future__ import annotations

import ipaddress
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

QUALITY_NAMES = {144: "Low", 240: "Low", 360: "SD", 480: "SD", 720: "HD", 1080: "Full HD", 1440: "2K", 2160: "4K", 4320: "8K"}
KNOWN_FORMATS = {"mp4", "mkv", "webm", "m3u8", "mpd", "mov", "avi", "ts", "m4v", "flv"}
MIME = {"mp4": "video/mp4", "m4v": "video/mp4", "mkv": "video/x-matroska", "webm": "video/webm", "mov": "video/quicktime", "avi": "video/x-msvideo",
        "ts": "video/mp2t", "m3u8": "application/vnd.apple.mpegurl", "mpd": "application/dash+xml", "flv": "video/x-flv"}
SUPPORTED_QUALITY_PARAMS = "360p, 480p, 720p, 1080p, 1440p, 2160p (or 4k, 2k, hd), best, worst, auto — only those the provider offers for the title"
_ALIASES = {"4k": 2160, "uhd": 2160, "2k": 1440, "qhd": 1440, "fhd": 1080, "fullhd": 1080, "hd": 720, "sd": 480}


class MediaError(Exception):
    def __init__(self, status: int, code: str, message: str, details=None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


def label(res: int) -> str:
    return f"{int(res)}p"


def parse_quality(q: str | None):
    """-> ('best'|'worst'|'res', value). 'auto' and empty mean best-within-plan."""
    v = (q or "best").strip().lower().replace(" ", "")
    if v in ("best", "auto", "highest", ""):
        return "best", None
    if v in ("worst", "lowest"):
        return "worst", None
    if v in _ALIASES:
        return "res", _ALIASES[v]
    m = re.fullmatch(r"(\d{3,4})p?", v)
    if m and 100 <= int(m.group(1)) <= 4320:
        return "res", int(m.group(1))
    raise MediaError(422, "invalid_quality", f"Unrecognised quality '{q}'. Use one of: {SUPPORTED_QUALITY_PARAMS}.")


def infer_format(url: str, declared: str | None = None) -> str | None:
    if declared and declared.lower().strip(".") in KNOWN_FORMATS:
        return declared.lower().strip(".")
    ext = urlparse(str(url)).path.rsplit(".", 1)[-1].lower() if "." in urlparse(str(url)).path else ""
    return ext if ext in KNOWN_FORMATS else None


def expiry_from_url(url: str) -> int | None:
    """Epoch seconds IF the URL itself carries a recognisable expiry parameter; otherwise None (we never guess)."""
    q = {k.lower(): v[0] for k, v in parse_qs(urlparse(str(url)).query).items()}
    for k in ("expires", "expire", "exp", "e", "x-expires", "expiry"):
        v = q.get(k)
        if v and v.isdigit():
            n = int(v)
            n = n // 1000 if n > 10**12 else n
            if 10**9 < n < 4 * 10**9:
                return n
    if q.get("x-amz-date") and q.get("x-amz-expires", "").isdigit():
        try:
            return int(datetime.strptime(q["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()) + int(q["x-amz-expires"])
        except ValueError:
            return None
    return None


def human_size(n: int | None) -> str | None:
    if not n or n < 0:
        return None
    x = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if x < 1024 or unit == "TB":
            return f"{x:.0f} {unit}" if unit == "B" else f"{x:.2f} {unit}"
        x /= 1024


def safe_filename(title: str, year: int | None, season: int, episode: int, res: int, ext: str | None) -> str:
    base = re.sub(r"[^A-Za-z0-9._ -]+", "", title or "media").strip(" .-_") or "media"
    base = re.sub(r"\s+", " ", base)[:80]
    parts = [base + (f" ({year})" if year and not season else "")]
    if season and episode:
        parts.append(f"S{int(season):02d}E{int(episode):02d}")
    parts.append(label(res))
    return " ".join(parts) + (f".{ext}" if ext else "")


def _opt(source: str, f: dict) -> dict:
    """Normalise one provider file (download MediaFileMetadata or StreamFileMetadata, as dicts) into an option."""
    res = int(f.get("resolution") or f.get("resolutions") or 0)
    url = str(f["url"])
    o = {"quality": label(res), "resolution": res, "name": QUALITY_NAMES.get(res), "format": infer_format(url, f.get("format")), "sizeBytes": f.get("size") or None,
         "size": human_size(f.get("size")), "source": source, "id": f.get("id"), "_url": url}
    if source == "stream":
        if f.get("codecName"):
            o["codec"] = f["codecName"]
        if f.get("duration"):
            o["durationSeconds"] = int(f["duration"])
            if f.get("size"):
                o["bitrateKbpsEstimate"] = round(f["size"] * 8 / f["duration"] / 1000)  # derived, labelled as an estimate
    exp = expiry_from_url(url)
    if exp:
        o["expiresAt"] = exp
    return {k: v for k, v in o.items() if v is not None}


def build_options(downloads: list[dict], streams: list[dict]) -> dict:
    """-> {'download': [...], 'stream': [...]} each sorted best-first, one entry per resolution."""
    def uniq(src, files):
        best = {}
        for f in files:
            o = _opt(src, f)
            if o["resolution"] and (o["resolution"] not in best or (o.get("sizeBytes") or 0) > (best[o["resolution"]].get("sizeBytes") or 0)):
                best[o["resolution"]] = o
        return sorted(best.values(), key=lambda x: -x["resolution"])
    return {"download": uniq("download", downloads), "stream": uniq("stream", streams)}


def public_option(o: dict) -> dict:
    return {k: v for k, v in o.items() if not k.startswith("_")}


def select(options: list[dict], quality: str | None, max_res: int):
    """Pick an option honouring the plan cap. Raises MediaError with the available list instead of silently substituting."""
    if not options:
        raise MediaError(404, "media_unavailable", "The provider returned no playable files for this title.")
    kind, want = parse_quality(quality)
    allowed = [o for o in options if o["resolution"] <= max_res]
    avail = [public_option(o) for o in options]
    if kind == "res":
        hit = next((o for o in options if o["resolution"] == want), None)
        if hit is None:
            raise MediaError(404, "quality_unavailable", f"{label(want)} is not available for this title.", {"available": [o["quality"] for o in options], "options": avail})
        if hit["resolution"] > max_res:
            raise MediaError(403, "quality_restricted", f"Your plan allows up to {label(max_res)}; {label(want)} requires a higher plan.",
                             {"maxQuality": label(max_res), "allowed": [o["quality"] for o in allowed], "available": [o["quality"] for o in options]})
        return hit, False
    if not allowed:
        raise MediaError(403, "quality_restricted", f"Every available quality exceeds your plan's limit of {label(max_res)}.",
                         {"maxQuality": label(max_res), "available": [o["quality"] for o in options]})
    return (allowed[-1] if kind == "worst" else allowed[0]), True   # options are sorted best-first


def subtitles(captions: list[dict]) -> list[dict]:
    return [{"id": c.get("id"), "language": c.get("lan"), "name": c.get("lanName"), "format": infer_format(str(c["url"])) or "srt", "url": str(c["url"]),
             "sizeBytes": c.get("size") or None, "delayMs": c.get("delay") or 0} for c in captions]


def category_for(route: str) -> str:
    r = route.lower()
    if r.endswith("/stream"):
        return "stream"
    if r.endswith("/download"):
        return "download"
    if r.endswith(("/qualities", "/titles/files")):
        return "qualities"
    if r.endswith(("/details", "/episodes")):
        return "details"
    if any(x in r for x in ("search", "suggestions", "trending", "homepage", "/hot", "popular")):
        return "search"
    return "other"


CATEGORIES = ("search", "details", "qualities", "stream", "download", "other")


def is_safe_media_url(url: str) -> bool:
    """SSRF guard for anything we will fetch server-side: http(s) only, no credentials, never loopback/private/link-local hosts."""
    try:
        u = urlparse(str(url))
        host = (u.hostname or "").lower()
    except ValueError:
        return False
    if u.scheme not in ("http", "https") or not host or u.username or u.password or host in ("localhost",) or host.endswith((".local", ".internal", ".localhost")):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified)
    except ValueError:
        return True  # a normal DNS name


RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def clean_range(header: str | None) -> str | None:
    """Only a single, well-formed byte range is forwarded; anything else is ignored (full response) rather than passed through."""
    if not header:
        return None
    m = RANGE_RE.match(header.strip())
    if not m or (m.group(1) == "" and m.group(2) == ""):
        return None
    return header.strip()


def stream_candidates(opts: dict) -> list[dict]:
    """Options usable for PLAYBACK: provider stream files first; resolutions only offered as direct downloadable files fall back to those
    (a direct MP4 URL plays in <video> and supports Range when the CDN does). Union by resolution keeps quality labels identical to /download."""
    by = {o["resolution"]: o for o in opts["download"]}
    by.update({o["resolution"]: o for o in opts["stream"]})
    return sorted(by.values(), key=lambda x: -x["resolution"])


def merge_qualities(opts: dict, max_res: int) -> list[dict]:
    res = sorted({o["resolution"] for o in opts["download"]} | {o["resolution"] for o in opts["stream"]}, reverse=True)
    dl = {o["resolution"]: o for o in opts["download"]}
    st = {o["resolution"]: o for o in opts["stream"]}
    out = []
    for r in res:
        e = {"quality": label(r), "resolution": r, "name": QUALITY_NAMES.get(r), "allowedByPlan": r <= max_res, "streamable": True, "downloadable": r in dl}
        if r in st:
            e["stream"] = {k: v for k, v in public_option(st[r]).items() if k not in ("quality", "resolution", "name", "source")}
        elif r in dl:
            e["stream"] = {"format": dl[r].get("format"), "via": "direct download file"}
        if r in dl:
            e["download"] = {k: v for k, v in public_option(dl[r]).items() if k not in ("quality", "resolution", "name", "source")}
        out.append(e)
    return out

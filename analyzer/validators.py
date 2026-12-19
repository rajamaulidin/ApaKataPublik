import re
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import parse_qs, urlparse

import googleapiclient.discovery
import google_play_scraper
import httplib2
from django.conf import settings
from django.core.cache import cache
from google_play_scraper.exceptions import GooglePlayScraperException, NotFoundError
from googleapiclient.errors import HttpError

YOUTUBE_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"})
PLAYSTORE_HOSTS = frozenset({"play.google.com"})

YOUTUBE_VIDEO_ID_RE = re.compile(r"\A[A-Za-z0-9_-]{11}\Z")
PLAYSTORE_APP_ID_RE = re.compile(r"\A[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+\Z")

_PLAYSTORE_SORT_MAP = {
    "NEWEST": google_play_scraper.Sort.NEWEST,
    "RELEVANT": google_play_scraper.Sort.MOST_RELEVANT,
}


@dataclass
class ParsedTarget:
    platform: Literal["YOUTUBE", "PLAYSTORE"]
    source_id: str
    normalized_url: str


@dataclass
class TargetProbeResult:
    valid: bool
    platform: str | None
    source_id: str | None
    title: str
    error_message: str | None
    normalized_url: str = field(default="", compare=False)


def _extract_youtube_video_id(hostname: str, parsed) -> str:
    if hostname == "youtu.be":
        segments = [seg for seg in parsed.path.split("/") if seg]
        if len(segments) != 1:
            raise ValueError(
                "Format URL youtu.be tidak valid. Gunakan format https://youtu.be/<video_id>."
            )
        video_id = segments[0]
    else:
        path = parsed.path
        segments = [seg for seg in path.split("/") if seg]
        if path.rstrip("/") == "/watch":
            v_vals = parse_qs(parsed.query, keep_blank_values=True).get("v")
            if not v_vals or len(v_vals) != 1:
                raise ValueError(
                    "URL YouTube /watch harus menyertakan tepat satu parameter ?v=<video_id>."
                )
            video_id = v_vals[0]
        elif len(segments) == 2 and segments[0] in ("shorts", "live"):
            video_id = segments[1]
        else:
            raise ValueError(
                "Format URL YouTube tidak didukung. Gunakan link watch?v=, youtu.be/, /shorts/, atau /live/."
            )

    if not YOUTUBE_VIDEO_ID_RE.match(video_id):
        raise ValueError(
            "ID video YouTube tidak valid (harus 11 karakter alfanumerik, '-', atau '_')."
        )
    return video_id


def _extract_playstore_app_id(parsed) -> str:
    if parsed.path.rstrip("/") != "/store/apps/details":
        raise ValueError(
            "Format URL Google Play Store harus berupa /store/apps/details?id=<app_id>."
        )
    id_vals = parse_qs(parsed.query, keep_blank_values=True).get("id")
    if not id_vals or len(id_vals) != 1:
        raise ValueError("URL Google Play Store harus menyertakan parameter ?id=<app_id>.")
    app_id = id_vals[0]
    if not PLAYSTORE_APP_ID_RE.match(app_id):
        raise ValueError("ID aplikasi Google Play Store tidak valid.")
    return app_id


def parse_target_url(url: str) -> ParsedTarget:
    """Validate URL against strict anti-SSRF allowlist and extract platform + source ID."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("URL target tidak boleh kosong.")

    cleaned = url.strip()
    if "\\" in cleaned or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("URL mengandung karakter yang tidak diizinkan.")

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError("URL harus diawali dengan skema http:// atau https://.")

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("URL tidak boleh mengandung kredensial atau karakter '@'.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Port pada URL tidak valid.") from exc

    if port is not None and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        raise ValueError("Port kustom pada URL tidak diizinkan.")

    hostname = (parsed.hostname or "").lower()
    if hostname in YOUTUBE_HOSTS:
        video_id = _extract_youtube_video_id(hostname, parsed)
        return ParsedTarget(
            platform="YOUTUBE",
            source_id=video_id,
            normalized_url=f"https://www.youtube.com/watch?v={video_id}",
        )

    if hostname in PLAYSTORE_HOSTS:
        app_id = _extract_playstore_app_id(parsed)
        return ParsedTarget(
            platform="PLAYSTORE",
            source_id=app_id,
            normalized_url=f"https://play.google.com/store/apps/details?id={app_id}",
        )

    raise ValueError(
        "Domain URL tidak diizinkan. Saat ini hanya mendukung link YouTube dan Google Play Store."
    )


def _extract_http_status(exc: HttpError) -> int | None:
    status = getattr(exc, "status_code", None)
    if status is None and getattr(exc, "resp", None) is not None:
        status = getattr(exc.resp, "status", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def _is_comments_disabled_error(exc: HttpError) -> bool:
    if _extract_http_status(exc) != 403:
        return False

    raw_content = (
        exc.content.decode("utf-8", errors="ignore")
        if isinstance(exc.content, bytes)
        else str(exc.content or "")
    )
    combined = f"{raw_content} {exc.error_details} {exc.reason}".lower()
    return "commentsdisabled" in combined


def _youtube_http_error_result(video_id: str, exc: HttpError, title: str = "") -> TargetProbeResult:
    if _is_comments_disabled_error(exc):
        msg = "Komentar pada video ini dinonaktifkan oleh pemilik channel."
    else:
        status = _extract_http_status(exc)
        if status == 404:
            msg = "Video YouTube tidak ditemukan atau tidak tersedia."
        elif status == 403:
            msg = "Gagal mengakses YouTube API (akses ditolak atau kuota API habis)."
        else:
            msg = "Gagal memverifikasi video YouTube. Silakan coba lagi beberapa saat lagi."
    return TargetProbeResult(
        valid=False,
        platform="YOUTUBE",
        source_id=video_id,
        title=title,
        error_message=msg,
    )


def _probe_youtube(video_id: str, youtube_client=None, normalized_url: str = "") -> TargetProbeResult:
    try:
        client = youtube_client or googleapiclient.discovery.build(
            "youtube",
            "v3",
            developerKey=settings.YOUTUBE_API_KEY,
            http=httplib2.Http(timeout=10),
        )
        video_response = (
            client.videos()
            .list(part="snippet,statistics", id=video_id)
            .execute()
        )
    except HttpError as exc:
        return _youtube_http_error_result(video_id, exc)
    except Exception:
        return TargetProbeResult(
            valid=False,
            platform="YOUTUBE",
            source_id=video_id,
            title="",
            error_message="Gagal terhubung ke YouTube API. Silakan coba lagi beberapa saat lagi.",
        )

    items = (video_response or {}).get("items") or []
    if not items:
        return TargetProbeResult(
            valid=False,
            platform="YOUTUBE",
            source_id=video_id,
            title="",
            error_message="Video YouTube tidak ditemukan atau bersifat privat.",
        )

    item = items[0]
    title = (item.get("snippet") or {}).get("title") or ""

    try:
        comment_response = (
            client.commentThreads()
            .list(part="id", videoId=video_id, maxResults=1)
            .execute()
        )
    except HttpError as exc:
        return _youtube_http_error_result(video_id, exc, title=title)
    except Exception:
        return TargetProbeResult(
            valid=False,
            platform="YOUTUBE",
            source_id=video_id,
            title=title,
            error_message="Gagal memeriksa ketersediaan komentar video YouTube. Silakan coba lagi.",
        )

    comment_items = (comment_response or {}).get("items") or []
    if not comment_items:
        return TargetProbeResult(
            valid=False,
            platform="YOUTUBE",
            source_id=video_id,
            title=title,
            error_message="Video ini belum memiliki komentar untuk dianalisis.",
        )

    return TargetProbeResult(
        valid=True,
        platform="YOUTUBE",
        source_id=video_id,
        title=title,
        error_message=None,
        normalized_url=normalized_url,
    )


def _probe_playstore(app_id: str, sort_order: str, normalized_url: str = "") -> TargetProbeResult:
    sort_enum = _PLAYSTORE_SORT_MAP[sort_order]

    try:
        app_info = google_play_scraper.app(app_id, lang="id", country="id")
    except NotFoundError:
        return TargetProbeResult(
            valid=False,
            platform="PLAYSTORE",
            source_id=app_id,
            title="",
            error_message="Aplikasi tidak ditemukan di Google Play Store.",
        )
    except (GooglePlayScraperException, Exception):
        return TargetProbeResult(
            valid=False,
            platform="PLAYSTORE",
            source_id=app_id,
            title="",
            error_message="Gagal mengakses Google Play Store. Silakan coba lagi beberapa saat lagi.",
        )

    if not app_info:
        return TargetProbeResult(
            valid=False,
            platform="PLAYSTORE",
            source_id=app_id,
            title="",
            error_message="Aplikasi tidak ditemukan di Google Play Store.",
        )

    title = app_info.get("title") or ""

    try:
        reviews_result = google_play_scraper.reviews(
            app_id,
            lang="id",
            country="id",
            sort=sort_enum,
            count=1,
        )
    except NotFoundError:
        return TargetProbeResult(
            valid=False,
            platform="PLAYSTORE",
            source_id=app_id,
            title=title,
            error_message="Aplikasi tidak ditemukan di Google Play Store.",
        )
    except (GooglePlayScraperException, Exception):
        return TargetProbeResult(
            valid=False,
            platform="PLAYSTORE",
            source_id=app_id,
            title=title,
            error_message="Gagal memeriksa ulasan Google Play Store. Silakan coba lagi beberapa saat lagi.",
        )

    reviews_list = reviews_result[0] if isinstance(reviews_result, tuple) else reviews_result
    if not reviews_list:
        return TargetProbeResult(
            valid=False,
            platform="PLAYSTORE",
            source_id=app_id,
            title=title,
            error_message="Aplikasi ini belum memiliki ulasan Bahasa Indonesia untuk dianalisis.",
        )

    return TargetProbeResult(
        valid=True,
        platform="PLAYSTORE",
        source_id=app_id,
        title=title,
        error_message=None,
        normalized_url=normalized_url,
    )


_TRANSIENT_PROBE_ERROR_MARKERS = (
    "gagal terhubung",
    "gagal mengakses",
    "gagal memverifikasi",
    "gagal memeriksa",
    "kuota api habis",
    "coba lagi",
)


def _is_cacheable_probe_result(result: TargetProbeResult) -> bool:
    if result.valid:
        return True
    err = (result.error_message or "").lower()
    return not any(marker in err for marker in _TRANSIENT_PROBE_ERROR_MARKERS)


def probe_target_availability(
    url: str,
    sort_order: str = "NEWEST",
    youtube_client=None,
    use_cache: bool = True,
) -> TargetProbeResult:
    """Validate URL safely and probe YouTube or Play Store availability without deducting quota."""
    try:
        parsed = parse_target_url(url)
    except ValueError as exc:
        return TargetProbeResult(
            valid=False,
            platform=None,
            source_id=None,
            title="",
            error_message=str(exc),
        )

    normalized_sort = (sort_order or "NEWEST").strip().upper()
    if normalized_sort not in _PLAYSTORE_SORT_MAP:
        return TargetProbeResult(
            valid=False,
            platform=parsed.platform,
            source_id=parsed.source_id,
            title="",
            error_message="Urutan komentar tidak valid. Pilih NEWEST atau RELEVANT.",
        )

    cache_ttl = int(getattr(settings, "PROBE_CACHE_TTL_SECONDS", 600) or 0)
    should_cache = use_cache and youtube_client is None and cache_ttl > 0
    cache_key = f"probe:v1:{parsed.platform}:{parsed.source_id}:{normalized_sort}"
    if should_cache:
        cached = cache.get(cache_key)
        if isinstance(cached, dict):
            return TargetProbeResult(**cached)

    if parsed.platform == "YOUTUBE":
        result = _probe_youtube(
            parsed.source_id,
            youtube_client=youtube_client,
            normalized_url=parsed.normalized_url,
        )
    else:
        result = _probe_playstore(parsed.source_id, normalized_sort, normalized_url=parsed.normalized_url)

    if should_cache and _is_cacheable_probe_result(result):
        cache.set(
            cache_key,
            {
                "valid": result.valid,
                "platform": result.platform,
                "source_id": result.source_id,
                "title": result.title,
                "error_message": result.error_message,
                "normalized_url": result.normalized_url,
            },
            timeout=cache_ttl,
        )
    return result

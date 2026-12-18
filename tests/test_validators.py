from unittest.mock import MagicMock

import googleapiclient.discovery
import google_play_scraper
import httplib2
import pytest
from django.conf import settings
from google_play_scraper import Sort
from google_play_scraper.exceptions import ExtraHTTPError, NotFoundError
from googleapiclient.errors import HttpError

from analyzer.validators import (
    ParsedTarget,
    TargetProbeResult,
    parse_target_url,
    probe_target_availability,
)


def _make_http_error(status: int, payload: bytes, reason: str = "Forbidden") -> HttpError:
    resp = httplib2.Response({"status": str(status), "reason": reason})
    return HttpError(resp, payload)


def _make_youtube_client(video_response: dict, comment_response: dict | Exception):
    client = MagicMock()
    client.videos.return_value.list.return_value.execute.return_value = video_response
    if isinstance(comment_response, Exception):
        client.commentThreads.return_value.list.return_value.execute.side_effect = comment_response
    else:
        client.commentThreads.return_value.list.return_value.execute.return_value = comment_response
    return client


@pytest.mark.parametrize(
    ("url", "expected_id"),
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://youtube.com/watch?v=dQw4w9WgXcQ&t=42s", "dQw4w9WgXcQ"),
        ("https://m.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://youtu.be/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://youtu.be/dQw4w9WgXcQ?si=abcdef", "dQw4w9WgXcQ"),
        ("https://youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/shorts/dQw4w9WgXcQ?feature=share", "dQw4w9WgXcQ"),
        ("http://m.youtube.com/shorts/AbCd_123-xy", "AbCd_123-xy"),
        ("https://www.youtube.com/live/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://youtube.com/live/AbCd_123-xy?si=live123", "AbCd_123-xy"),
    ],
)
def test_parse_target_url_valid_youtube_variants(url, expected_id):
    parsed = parse_target_url(url)

    assert isinstance(parsed, ParsedTarget)
    assert parsed.platform == "YOUTUBE"
    assert parsed.source_id == expected_id
    assert parsed.normalized_url == f"https://www.youtube.com/watch?v={expected_id}"


@pytest.mark.parametrize(
    ("url", "expected_id"),
    [
        ("https://play.google.com/store/apps/details?id=com.gojek.app&hl=id", "com.gojek.app"),
        ("https://play.google.com/store/apps/details?id=id.dana_wallet.app1&gl=ID", "id.dana_wallet.app1"),
    ],
)
def test_parse_target_url_valid_playstore(url, expected_id):
    parsed = parse_target_url(url)

    assert isinstance(parsed, ParsedTarget)
    assert parsed.platform == "PLAYSTORE"
    assert parsed.source_id == expected_id
    assert parsed.normalized_url == f"https://play.google.com/store/apps/details?id={expected_id}"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "http://127.0.0.1/watch?v=dQw4w9WgXcQ",
        "http://169.254.169.254/latest/meta-data",
        "http://localhost/watch?v=dQw4w9WgXcQ",
        "http://[::1]/watch?v=dQw4w9WgXcQ",
        "https://evil.com/youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com.evil.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com@evil.com/watch?v=dQw4w9WgXcQ",
        "https://user:pass@www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com:8080/watch?v=dQw4w9WgXcQ",
        "https://youtube.com\\@evil.com/watch?v=dQw4w9WgXcQ",
        "https://tiktok.com/@user/video/123",
        "ftp://youtube.com/watch?v=dQw4w9WgXcQ",
        "youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/watch?v=too_short",
        "https://www.youtube.com/watch?v=waytoolongvideoid123",
        "https://youtu.be/bad!char123",
        "https://youtu.be/",
        "https://play.google.com/store/apps/details?id=invalid",
        "https://play.google.com/store/apps/details?id=123.bad",
        "https://play.google.com/store/books/details?id=com.gojek.app",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&v=AbCdEfGhIjK",
        "https://youtube.com%40evil.com/watch?v=dQw4w9WgXcQ",
    ],
)
def test_anti_ssrf_and_invalid_urls_rejected(bad_url, monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("External network probe must not be called for invalid URLs")

    monkeypatch.setattr(googleapiclient.discovery, "build", fail_if_called)
    monkeypatch.setattr(google_play_scraper, "app", fail_if_called)
    monkeypatch.setattr(google_play_scraper, "reviews", fail_if_called)

    with pytest.raises(ValueError):
        parse_target_url(bad_url)

    result = probe_target_availability(bad_url)
    assert isinstance(result, TargetProbeResult)
    assert result.valid is False
    assert result.platform is None
    assert result.source_id is None
    assert result.error_message


def test_youtube_probe_missing_video():
    yt = _make_youtube_client(
        video_response={"items": []},
        comment_response={"items": []},
    )

    result = probe_target_availability("https://www.youtube.com/watch?v=dQw4w9WgXcQ", youtube_client=yt)

    assert result.valid is False
    assert result.platform == "YOUTUBE"
    assert result.source_id == "dQw4w9WgXcQ"
    assert result.error_message
    yt.videos.return_value.list.assert_called_once_with(part="snippet,statistics", id="dQw4w9WgXcQ")
    yt.commentThreads.return_value.list.assert_not_called()


def test_youtube_probe_comments_disabled_403():
    err = _make_http_error(
        403,
        b'{"error": {"code": 403, "message": "Comments disabled", "errors": [{"reason": "commentsDisabled"}]}}',
    )
    yt = _make_youtube_client(
        video_response={"items": [{"snippet": {"title": "Video Tertutup"}, "statistics": {}}]},
        comment_response=err,
    )

    result = probe_target_availability("https://youtu.be/dQw4w9WgXcQ", youtube_client=yt)

    assert result.valid is False
    assert result.platform == "YOUTUBE"
    assert result.source_id == "dQw4w9WgXcQ"
    assert "dinonaktifkan" in (result.error_message or "").lower()


def test_youtube_probe_zero_comments():
    yt = _make_youtube_client(
        video_response={"items": [{"snippet": {"title": "Video Kosong"}, "statistics": {"commentCount": "0"}}]},
        comment_response={"items": []},
    )

    result = probe_target_availability("https://youtube.com/shorts/dQw4w9WgXcQ", youtube_client=yt)

    assert result.valid is False
    assert result.platform == "YOUTUBE"
    assert result.source_id == "dQw4w9WgXcQ"
    assert result.error_message


def test_youtube_probe_valid_video_via_injected_client_and_settings_build(monkeypatch):
    yt = _make_youtube_client(
        video_response={"items": [{"snippet": {"title": "Ulasan Publik RI"}, "statistics": {"commentCount": "42"}}]},
        comment_response={"items": [{"id": "c1"}]},
    )

    result = probe_target_availability("https://m.youtube.com/watch?v=dQw4w9WgXcQ", youtube_client=yt)

    assert result == TargetProbeResult(
        valid=True,
        platform="YOUTUBE",
        source_id="dQw4w9WgXcQ",
        title="Ulasan Publik RI",
        error_message=None,
    )
    yt.commentThreads.return_value.list.assert_called_once_with(
        part="id", videoId="dQw4w9WgXcQ", maxResults=1
    )

    monkeypatch.setattr(settings, "YOUTUBE_API_KEY", "test-yt-key")
    build_calls = []

    def fake_build(service_name, version, developerKey=None, http=None, **kwargs):
        build_calls.append((service_name, version, developerKey, getattr(http, "timeout", None)))
        return yt

    monkeypatch.setattr(googleapiclient.discovery, "build", fake_build)
    built_result = probe_target_availability("https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    assert built_result.valid is True
    assert built_result.title == "Ulasan Publik RI"
    assert built_result.normalized_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert build_calls == [("youtube", "v3", "test-yt-key", 10)]


def test_playstore_probe_not_found(monkeypatch):
    monkeypatch.setattr(google_play_scraper, "app", MagicMock(side_effect=NotFoundError("not found")))
    reviews_mock = MagicMock()
    monkeypatch.setattr(google_play_scraper, "reviews", reviews_mock)

    result = probe_target_availability("https://play.google.com/store/apps/details?id=com.tidak.ada")

    assert result.valid is False
    assert result.platform == "PLAYSTORE"
    assert result.source_id == "com.tidak.ada"
    assert result.error_message
    reviews_mock.assert_not_called()


def test_playstore_probe_zero_indonesian_reviews(monkeypatch):
    monkeypatch.setattr(google_play_scraper, "app", MagicMock(return_value={"title": "App Sepi"}))
    monkeypatch.setattr(google_play_scraper, "reviews", MagicMock(return_value=([], None)))

    result = probe_target_availability("https://play.google.com/store/apps/details?id=com.sepi.app")

    assert result.valid is False
    assert result.platform == "PLAYSTORE"
    assert result.source_id == "com.sepi.app"
    assert result.error_message


def test_playstore_probe_valid_app_and_sort_order(monkeypatch):
    app_mock = MagicMock(return_value={"title": "Gojek"})
    reviews_mock = MagicMock(return_value=([{"content": "Sangat membantu!"}], None))
    monkeypatch.setattr(google_play_scraper, "app", app_mock)
    monkeypatch.setattr(google_play_scraper, "reviews", reviews_mock)

    result_newest = probe_target_availability(
        "https://play.google.com/store/apps/details?id=com.gojek.app&hl=id"
    )
    assert result_newest == TargetProbeResult(
        valid=True,
        platform="PLAYSTORE",
        source_id="com.gojek.app",
        title="Gojek",
        error_message=None,
    )
    app_mock.assert_called_with("com.gojek.app", lang="id", country="id")
    reviews_mock.assert_called_with("com.gojek.app", lang="id", country="id", sort=Sort.NEWEST, count=1)

    probe_target_availability(
        "https://play.google.com/store/apps/details?id=com.gojek.app",
        sort_order="RELEVANT",
    )
    reviews_mock.assert_called_with(
        "com.gojek.app", lang="id", country="id", sort=Sort.MOST_RELEVANT, count=1
    )


def test_analyzer_app_and_youtube_api_key_configured():
    assert "analyzer" in settings.INSTALLED_APPS
    assert hasattr(settings, "YOUTUBE_API_KEY")


def test_probe_rejects_invalid_sort_order_and_handles_upstream_errors(monkeypatch):
    invalid_sort = probe_target_availability(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        sort_order="OLDEST",
    )
    assert invalid_sort.valid is False
    assert invalid_sort.platform == "YOUTUBE"
    assert invalid_sort.error_message

    quota_err = _make_http_error(
        403,
        b'{"error": {"code": 403, "message": "Quota exceeded", "errors": [{"reason": "quotaExceeded"}]}}',
    )
    yt = _make_youtube_client(
        video_response={"items": [{"snippet": {"title": "Video"}, "statistics": {"commentCount": "5"}}]},
        comment_response=quota_err,
    )
    yt_err_res = probe_target_availability("https://www.youtube.com/watch?v=dQw4w9WgXcQ", youtube_client=yt)
    assert yt_err_res.valid is False
    assert "dinonaktifkan" not in (yt_err_res.error_message or "").lower()
    assert yt_err_res.error_message

    monkeypatch.setattr(google_play_scraper, "app", MagicMock(side_effect=ExtraHTTPError("503")))
    ps_err_res = probe_target_availability("https://play.google.com/store/apps/details?id=com.gojek.app")
    assert ps_err_res.valid is False
    assert ps_err_res.platform == "PLAYSTORE"
    assert ps_err_res.error_message


def test_youtube_probe_accepts_non_empty_comments_even_when_comment_count_lags_zero():
    yt = _make_youtube_client(
        video_response={"items": [{"snippet": {"title": "Video Baru Tayang"}, "statistics": {"commentCount": "0"}}]},
        comment_response={"items": [{"id": "c_first"}]},
    )

    result = probe_target_availability("https://www.youtube.com/live/dQw4w9WgXcQ", youtube_client=yt)

    assert result.valid is True
    assert result.platform == "YOUTUBE"
    assert result.source_id == "dQw4w9WgXcQ"
    assert result.title == "Video Baru Tayang"

from datetime import datetime, timezone
from unittest.mock import MagicMock

import googleapiclient.discovery
import google_play_scraper
import pytest
from django.conf import settings
from google_play_scraper import Sort

from analyzer.crawlers import (
    crawl_comments,
    crawl_playstore_reviews,
    crawl_youtube_comments,
)

EXPECTED_KEYS = {"comment_id", "author", "text", "like_count", "published_at", "rating"}


def _make_youtube_items(start: int, count: int) -> list[dict]:
    items = []
    for i in range(start, start + count):
        items.append(
            {
                "id": f"yt-comment-{i}",
                "snippet": {
                    "topLevelComment": {
                        "id": f"yt-comment-{i}",
                        "snippet": {
                            "authorDisplayName": f"User {i}",
                            "textDisplay": f"Komentar bagus ke-{i}",
                            "likeCount": i,
                            "publishedAt": f"2026-01-01T00:00:{i % 60:02d}Z",
                        },
                    }
                },
            }
        )
    return items


def _make_playstore_reviews(start: int, count: int) -> list[dict]:
    items = []
    for i in range(start, start + count):
        items.append(
            {
                "reviewId": f"ps-review-{i}",
                "userName": f"Pengulas {i}",
                "content": f"Aplikasi mantap {i}",
                "thumbsUpCount": i * 2,
                "at": datetime(2026, 1, 2, 10, i % 60, 0, tzinfo=timezone.utc),
                "score": (i % 5) + 1,
            }
        )
    return items


def test_youtube_crawler_pagination_caps_at_max_comments_and_top_level_only():
    page_1 = {"items": _make_youtube_items(0, 100), "nextPageToken": "page-2-token"}
    page_2 = {"items": _make_youtube_items(100, 100), "nextPageToken": "page-3-token"}

    client = MagicMock()
    client.commentThreads.return_value.list.return_value.execute.side_effect = [page_1, page_2]

    progress_updates: list[int] = []
    records = crawl_youtube_comments(
        video_id="dQw4w9WgXcQ",
        sort_order="NEWEST",
        max_comments=150,
        progress_cb=progress_updates.append,
        youtube_client=client,
    )

    assert len(records) == 150
    assert progress_updates == [100, 150]

    list_calls = client.commentThreads.return_value.list.call_args_list
    assert len(list_calls) == 2

    first_kwargs = list_calls[0].kwargs
    assert first_kwargs["part"] == "snippet"
    assert "replies" not in first_kwargs["part"]
    assert first_kwargs["videoId"] == "dQw4w9WgXcQ"
    assert first_kwargs["textFormat"] == "plainText"
    assert first_kwargs["order"] == "time"
    assert first_kwargs["maxResults"] == 100
    assert first_kwargs.get("pageToken") is None

    second_kwargs = list_calls[1].kwargs
    assert second_kwargs["part"] == "snippet"
    assert second_kwargs["pageToken"] == "page-2-token"
    assert second_kwargs["order"] == "time"

    for record in records:
        assert set(record.keys()) == EXPECTED_KEYS
        assert record["rating"] is None
    assert records[0]["comment_id"] == "yt-comment-0"
    assert records[0]["author"] == "User 0"
    assert records[0]["text"] == "Komentar bagus ke-0"
    assert records[0]["like_count"] == 0
    assert records[0]["published_at"] == "2026-01-01T00:00:00Z"
    assert records[149]["comment_id"] == "yt-comment-149"


def test_youtube_crawler_relevant_order_and_default_client_from_settings(monkeypatch):
    client = MagicMock()
    client.commentThreads.return_value.list.return_value.execute.return_value = {
        "items": _make_youtube_items(0, 3),
    }

    build_mock = MagicMock(return_value=client)
    monkeypatch.setattr(googleapiclient.discovery, "build", build_mock)
    monkeypatch.setattr(settings, "YOUTUBE_API_KEY", "yt-crawler-key")

    records = crawl_youtube_comments(
        video_id="dQw4w9WgXcQ",
        sort_order="RELEVANT",
        max_comments=10,
    )

    build_mock.assert_called_once()
    call_args, call_kwargs = build_mock.call_args
    assert call_args == ("youtube", "v3")
    assert call_kwargs["developerKey"] == "yt-crawler-key"
    assert call_kwargs["http"].timeout == 20
    call_kwargs = client.commentThreads.return_value.list.call_args.kwargs
    assert call_kwargs["order"] == "relevance"
    assert call_kwargs["part"] == "snippet"
    assert call_kwargs["textFormat"] == "plainText"
    assert len(records) == 3


def test_playstore_crawler_pagination_indonesian_locale_and_sleep(monkeypatch):
    batch_1 = _make_playstore_reviews(0, 80)
    batch_2 = _make_playstore_reviews(80, 80)

    reviews_mock = MagicMock(
        side_effect=[
            (batch_1, "cursor-2"),
            (batch_2, "cursor-3"),
        ]
    )
    sleep_mock = MagicMock()
    monkeypatch.setattr(google_play_scraper, "reviews", reviews_mock)
    monkeypatch.setattr("analyzer.crawlers.time.sleep", sleep_mock)

    progress_updates: list[int] = []
    records = crawl_playstore_reviews(
        app_id="com.gojek.app",
        sort_order="NEWEST",
        max_comments=120,
        progress_cb=progress_updates.append,
        sleep_sec=0.15,
    )

    assert len(records) == 120
    assert progress_updates == [80, 120]
    assert reviews_mock.call_count == 2
    sleep_mock.assert_called_once_with(0.15)

    first_args, first_kwargs = reviews_mock.call_args_list[0]
    assert first_args[0] == "com.gojek.app"
    assert first_kwargs["lang"] == "id"
    assert first_kwargs["country"] == "id"
    assert first_kwargs["sort"] == Sort.NEWEST
    assert first_kwargs.get("continuation_token") is None

    second_args, second_kwargs = reviews_mock.call_args_list[1]
    assert second_args[0] == "com.gojek.app"
    assert second_kwargs["lang"] == "id"
    assert second_kwargs["country"] == "id"
    assert second_kwargs["sort"] == Sort.NEWEST
    assert second_kwargs["continuation_token"] == "cursor-2"

    for record in records:
        assert set(record.keys()) == EXPECTED_KEYS
        assert isinstance(record["rating"], int)
        assert 1 <= record["rating"] <= 5
        assert isinstance(record["published_at"], str)
        datetime.fromisoformat(record["published_at"])
    assert records[0]["comment_id"] == "ps-review-0"
    assert records[0]["author"] == "Pengulas 0"
    assert records[0]["text"] == "Aplikasi mantap 0"
    assert records[0]["like_count"] == 0
    assert records[119]["comment_id"] == "ps-review-119"


def test_playstore_crawler_most_relevant_stops_when_token_exhausted(monkeypatch):
    batch_1 = _make_playstore_reviews(0, 10)
    exhausted_token = MagicMock(token=None)

    reviews_mock = MagicMock(return_value=(batch_1, exhausted_token))
    sleep_mock = MagicMock()
    monkeypatch.setattr(google_play_scraper, "reviews", reviews_mock)
    monkeypatch.setattr("analyzer.crawlers.time.sleep", sleep_mock)

    records = crawl_playstore_reviews(
        app_id="com.gojek.app",
        sort_order="RELEVANT",
        max_comments=50,
        sleep_sec=0,
    )

    assert len(records) == 10
    assert reviews_mock.call_count == 1
    assert reviews_mock.call_args.kwargs["sort"] == Sort.MOST_RELEVANT
    sleep_mock.assert_not_called()


def test_crawl_comments_dispatcher_routes_and_validates(monkeypatch):
    yt_mock = MagicMock(return_value=[{"comment_id": "y1"}])
    ps_mock = MagicMock(return_value=[{"comment_id": "p1"}])
    monkeypatch.setattr("analyzer.crawlers.crawl_youtube_comments", yt_mock)
    monkeypatch.setattr("analyzer.crawlers.crawl_playstore_reviews", ps_mock)

    cb = MagicMock()
    yt_res = crawl_comments("YOUTUBE", "dQw4w9WgXcQ", "NEWEST", 100, progress_cb=cb)
    ps_res = crawl_comments("PLAYSTORE", "com.gojek.app", "RELEVANT", 200, progress_cb=cb)

    assert yt_res == [{"comment_id": "y1"}]
    assert ps_res == [{"comment_id": "p1"}]
    yt_mock.assert_called_once_with(
        video_id="dQw4w9WgXcQ",
        sort_order="NEWEST",
        max_comments=100,
        progress_cb=cb,
    )
    ps_mock.assert_called_once_with(
        app_id="com.gojek.app",
        sort_order="RELEVANT",
        max_comments=200,
        progress_cb=cb,
    )

    with pytest.raises(ValueError):
        crawl_comments("TIKTOK", "123", "NEWEST", 50)

    with pytest.raises(ValueError):
        crawl_comments("YOUTUBE", "dQw4w9WgXcQ", "TOP", 50)

    with pytest.raises(ValueError):
        crawl_youtube_comments("dQw4w9WgXcQ", "INVALID", 50, youtube_client=MagicMock())

    with pytest.raises(ValueError):
        crawl_playstore_reviews("com.gojek.app", "INVALID", 50, sleep_sec=0)

import time
from collections.abc import Callable

import googleapiclient.discovery
import google_play_scraper
import httplib2
from django.conf import settings

_YOUTUBE_SORT_MAP = {
    "NEWEST": "time",
    "RELEVANT": "relevance",
}

_PLAYSTORE_SORT_MAP = {
    "NEWEST": google_play_scraper.Sort.NEWEST,
    "RELEVANT": google_play_scraper.Sort.MOST_RELEVANT,
}


def _normalize_sort_order(sort_order: str) -> str:
    normalized = sort_order.strip().upper() if isinstance(sort_order, str) else ""
    if normalized not in _YOUTUBE_SORT_MAP:
        raise ValueError(f"Unsupported sort_order: {sort_order!r}. Expected 'NEWEST' or 'RELEVANT'.")
    return normalized


def _normalize_youtube_item(item: dict) -> dict:
    snippet = item.get("snippet") or {}
    top_level = snippet.get("topLevelComment") or {}
    comment_snippet = top_level.get("snippet") or {}
    text = comment_snippet.get("textDisplay")
    if text is None:
        text = comment_snippet.get("textOriginal") or ""

    return {
        "comment_id": str(top_level.get("id") or item.get("id") or ""),
        "author": str(comment_snippet.get("authorDisplayName") or ""),
        "text": str(text),
        "like_count": int(comment_snippet.get("likeCount") or 0),
        "published_at": str(comment_snippet.get("publishedAt") or ""),
        "rating": None,
    }


def _normalize_playstore_review(review: dict) -> dict:
    raw_at = review.get("at")
    if hasattr(raw_at, "isoformat"):
        published_at = raw_at.isoformat()
    elif raw_at is None:
        published_at = ""
    else:
        published_at = str(raw_at)

    score = review.get("score")
    rating = int(score) if score is not None else None

    return {
        "comment_id": str(review.get("reviewId") or ""),
        "author": str(review.get("userName") or ""),
        "text": str(review.get("content") or ""),
        "like_count": int(review.get("thumbsUpCount") or 0),
        "published_at": published_at,
        "rating": rating,
    }


def crawl_youtube_comments(
    video_id: str,
    sort_order: str,
    max_comments: int,
    progress_cb: Callable[[int], None] | None = None,
    youtube_client=None,
) -> list[dict]:
    """Fetch top-level YouTube comments (no replies) up to max_comments."""
    normalized_sort = _normalize_sort_order(sort_order)
    if max_comments <= 0:
        return []

    client = youtube_client or googleapiclient.discovery.build(
        "youtube",
        "v3",
        developerKey=settings.YOUTUBE_API_KEY,
        http=httplib2.Http(timeout=20),
    )
    order = _YOUTUBE_SORT_MAP[normalized_sort]

    records: list[dict] = []
    page_token: str | None = None

    while len(records) < max_comments:
        request_kwargs = {
            "part": "snippet",
            "videoId": video_id,
            "textFormat": "plainText",
            "order": order,
            "maxResults": 100,
        }
        if page_token is not None:
            request_kwargs["pageToken"] = page_token

        response = client.commentThreads().list(**request_kwargs).execute() or {}
        items = response.get("items") or []
        if not items:
            break

        remaining = max_comments - len(records)
        for item in items[:remaining]:
            records.append(_normalize_youtube_item(item))

        if progress_cb is not None:
            progress_cb(len(records))

        page_token = response.get("nextPageToken")
        if not page_token:
            break

    return records


def crawl_playstore_reviews(
    app_id: str,
    sort_order: str,
    max_comments: int,
    progress_cb: Callable[[int], None] | None = None,
    sleep_sec: float = 0.2,
) -> list[dict]:
    """Fetch Indonesian Google Play Store reviews (lang='id', country='id') up to max_comments."""
    normalized_sort = _normalize_sort_order(sort_order)
    if max_comments <= 0:
        return []

    sort_enum = _PLAYSTORE_SORT_MAP[normalized_sort]
    records: list[dict] = []
    continuation_token = None

    while len(records) < max_comments:
        remaining = max_comments - len(records)
        request_kwargs = {
            "lang": "id",
            "country": "id",
            "sort": sort_enum,
            "count": min(100, remaining),
        }
        if continuation_token is not None:
            request_kwargs["continuation_token"] = continuation_token

        result = google_play_scraper.reviews(app_id, **request_kwargs)
        batch, continuation_token = result if isinstance(result, tuple) else (result, None)
        if not batch:
            break

        for review in batch[:remaining]:
            records.append(_normalize_playstore_review(review))

        if progress_cb is not None:
            progress_cb(len(records))

        next_cursor = getattr(continuation_token, "token", continuation_token)
        if len(records) >= max_comments or not continuation_token or next_cursor is None:
            break

        if sleep_sec > 0:
            time.sleep(sleep_sec)

    return records


def crawl_comments(
    platform: str,
    source_id: str,
    sort_order: str,
    max_comments: int,
    progress_cb: Callable[[int], None] | None = None,
) -> list[dict]:
    """Dispatch comment crawling to the appropriate platform crawler."""
    normalized_platform = platform.strip().upper() if isinstance(platform, str) else ""
    _normalize_sort_order(sort_order)

    if normalized_platform == "YOUTUBE":
        return crawl_youtube_comments(
            video_id=source_id,
            sort_order=sort_order,
            max_comments=max_comments,
            progress_cb=progress_cb,
        )
    if normalized_platform == "PLAYSTORE":
        return crawl_playstore_reviews(
            app_id=source_id,
            sort_order=sort_order,
            max_comments=max_comments,
            progress_cb=progress_cb,
        )
    raise ValueError(f"Unsupported platform: {platform!r}")

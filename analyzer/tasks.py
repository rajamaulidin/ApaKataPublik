import inspect
import logging
import re
import shutil
from datetime import timedelta
from pathlib import Path

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from analyzer.assets import generate_job_assets
from analyzer.crawlers import crawl_comments
from analyzer.models import AnalysisJob
from analyzer.nlp import analyze_sentiment, preprocess_comments
from billing.quota import refund_quota_for_job

logger = logging.getLogger(__name__)

ASSET_RETENTION_DAYS = 30
ASSET_PATH_FIELDS = (
    "raw_csv_path",
    "clean_csv_path",
    "labeled_csv_path",
    "chart_dist_png_path",
    "wordcloud_png_path",
    "wordcloud_pos_png_path",
    "wordcloud_neg_png_path",
)
_SENSITIVE_QUERY_PARAM_RE = re.compile(r"(?i)\b(api_key|access_token|key|token|secret)=([^\s&\"'>)]+)")


def _format_error_message(exc: Exception, max_length: int = 1000) -> str:
    detail = " ".join(str(exc).split())
    if not detail:
        return exc.__class__.__name__
    detail = _SENSITIVE_QUERY_PARAM_RE.sub(r"\1=[REDACTED]", detail)
    api_key = getattr(settings, "YOUTUBE_API_KEY", "")
    if api_key:
        detail = detail.replace(api_key, "[REDACTED]")
    message = f"{exc.__class__.__name__}: {detail}" if exc.__class__.__name__ not in detail else detail
    return message[:max_length]


def _update_stage(job: AnalysisJob, status: str, progress_percent: int, **fields) -> None:
    job.status = status
    job.progress_percent = progress_percent
    for name, value in fields.items():
        setattr(job, name, value)
    job.save(update_fields=["status", "progress_percent", "updated_at", *fields.keys()])


def fail_and_refund_job(
    job: AnalysisJob,
    exc: Exception,
    *,
    context_label: str = "Analysis job",
) -> bool:
    """Mark job FAILED with sanitized error, idempotently refund quota, and stamp refunded_at."""
    clean_error = _format_error_message(exc)
    logger.error("%s %s failed: %s", context_label, job.id, clean_error)
    job.status = AnalysisJob.Status.FAILED
    job.error_message = clean_error
    job.save(update_fields=["status", "error_message", "updated_at"])
    try:
        refunded = refund_quota_for_job(
            user_id=job.user_id,
            quota_source=job.quota_source,
            job_id=job.id,
        )
    except Exception:
        logger.exception("Auto-refund failed for job %s", job.id)
        return False
    if refunded:
        job.refunded_at = timezone.now()
        job.save(update_fields=["refunded_at"])
    return refunded


@shared_task(soft_time_limit=1500, time_limit=1620)
def run_analysis_job(job_id: str) -> str:
    """Execute crawl -> preprocess -> label -> asset generation for an AnalysisJob with auto-refund on failure."""
    job = AnalysisJob.objects.get(pk=job_id)

    updated = AnalysisJob.objects.filter(
        id=job.id,
        status=AnalysisJob.Status.QUEUED,
    ).update(
        status=AnalysisJob.Status.CRAWLING,
        progress_percent=10,
        updated_at=timezone.now(),
    )
    if updated == 0:
        job.refresh_from_db(fields=["status"])
        return job.status

    job.status = AnalysisJob.Status.CRAWLING
    job.progress_percent = 10

    try:
        def _on_crawl_progress(fetched_count: int) -> None:
            ratio = min(fetched_count / max(job.max_comments, 1), 1.0)
            pct = min(40, max(10, 10 + int(round(ratio * 30))))
            if pct > job.progress_percent:
                job.progress_percent = pct
                job.save(update_fields=["progress_percent", "updated_at"])

        raw_records = crawl_comments(
            platform=job.platform,
            source_id=job.source_id,
            sort_order=job.sort_order,
            max_comments=job.max_comments,
            progress_cb=_on_crawl_progress,
        )
        if not raw_records:
            raise RuntimeError("Tidak ada komentar yang berhasil ditarik dari sumber target.")

        _update_stage(job, AnalysisJob.Status.PREPROCESSING, 45)
        prep = preprocess_comments(raw_records)
        prep_counts = {
            "raw_count": prep.raw_count,
            "duplicate_removed_count": prep.duplicate_removed_count,
            "empty_removed_count": prep.empty_removed_count,
            "clean_count": prep.clean_count,
        }

        if prep.clean_count > 0:
            _update_stage(job, AnalysisJob.Status.LABELING, 65, **prep_counts)

            def _on_label_progress(processed: int, total: int) -> None:
                ratio = min(processed / max(total, 1), 1.0)
                pct = min(84, max(65, 65 + int(round(ratio * 19))))
                if pct >= job.progress_percent + 2 or pct == 84:
                    job.progress_percent = pct
                    job.save(update_fields=["progress_percent", "updated_at"])

            if "progress_cb" in inspect.signature(analyze_sentiment).parameters:
                labeled_df, sentiment_summary, avg_confidence = analyze_sentiment(
                    prep.clean_df, progress_cb=_on_label_progress
                )
            else:
                labeled_df, sentiment_summary, avg_confidence = analyze_sentiment(prep.clean_df)
            _update_stage(
                job,
                AnalysisJob.Status.GENERATING_ASSETS,
                85,
                sentiment_summary=sentiment_summary,
                avg_confidence=avg_confidence,
            )
        else:
            labeled_df, sentiment_summary, avg_confidence = None, None, None
            _update_stage(job, AnalysisJob.Status.GENERATING_ASSETS, 85, **prep_counts)

        assets = generate_job_assets(
            job_uuid=str(job.id),
            platform=job.platform,
            source_title=job.source_title,
            prep=prep,
            labeled_df=labeled_df,
            summary=sentiment_summary,
            avg_confidence=avg_confidence,
            storage_root=Path(settings.PRIVATE_STORAGE_ROOT),
        )

        extra_complete_fields = {}
        if isinstance(sentiment_summary, dict):
            summary_updated = False
            if not sentiment_summary.get("top_keywords") and assets.top_keywords:
                sentiment_summary["top_keywords"] = [[w, c] for w, c in assets.top_keywords]
                summary_updated = True
            if assets.top_keywords_positive:
                sentiment_summary["top_keywords_positive"] = [[w, c] for w, c in assets.top_keywords_positive]
                summary_updated = True
            if assets.top_keywords_negative:
                sentiment_summary["top_keywords_negative"] = [[w, c] for w, c in assets.top_keywords_negative]
                summary_updated = True
            if assets.top_phrases_positive:
                sentiment_summary["top_phrases_positive"] = [[p, c] for p, c in assets.top_phrases_positive]
                summary_updated = True
            if assets.top_phrases_negative:
                sentiment_summary["top_phrases_negative"] = [[p, c] for p, c in assets.top_phrases_negative]
                summary_updated = True
            if assets.representative_comments:
                sentiment_summary["representative_comments"] = assets.representative_comments
                summary_updated = True
            if summary_updated:
                extra_complete_fields["sentiment_summary"] = sentiment_summary

        completed_at = timezone.now()
        _update_stage(
            job,
            AnalysisJob.Status.COMPLETED,
            100,
            bab4_summary=assets.bab4_summary,
            raw_csv_path=assets.raw_csv_path,
            clean_csv_path=assets.clean_csv_path,
            labeled_csv_path=assets.full_csv_path,
            chart_dist_png_path=assets.chart_dist_png_path,
            wordcloud_png_path=assets.wordcloud_png_path,
            wordcloud_pos_png_path=assets.wordcloud_pos_png_path,
            wordcloud_neg_png_path=assets.wordcloud_neg_png_path,
            completed_at=completed_at,
            assets_expired_at=completed_at + timedelta(days=ASSET_RETENTION_DAYS),
            **extra_complete_fields,
        )
        return job.status
    except (SoftTimeLimitExceeded, Exception) as exc:
        if isinstance(exc, SoftTimeLimitExceeded):
            err = RuntimeError("Proses analisis melebihi batas waktu maksimum. Kuota Anda dikembalikan otomatis.")
            fail_and_refund_job(job, err)
        else:
            fail_and_refund_job(job, exc)
        return job.status


@shared_task
def recover_stale_jobs(stale_minutes: int = 30, queued_stale_minutes: int = 90) -> int:
    """Atomically fail and auto-refund active jobs that stopped making progress without clobbering finished jobs."""
    now = timezone.now()
    running_cutoff = now - timedelta(minutes=stale_minutes)
    queued_cutoff = now - timedelta(minutes=queued_stale_minutes)
    running_statuses = (
        AnalysisJob.Status.CRAWLING,
        AnalysisJob.Status.PREPROCESSING,
        AnalysisJob.Status.LABELING,
        AnalysisJob.Status.GENERATING_ASSETS,
    )
    stale_filter = (
        Q(status__in=running_statuses, updated_at__lte=running_cutoff)
        | Q(status=AnalysisJob.Status.QUEUED, updated_at__lte=queued_cutoff)
    )
    candidate_ids = list(
        AnalysisJob.objects.filter(stale_filter).values_list("id", flat=True)
    )
    recovered = 0
    for job_id in candidate_ids:
        with transaction.atomic():
            job = (
                AnalysisJob.objects.select_for_update(skip_locked=True)
                .filter(pk=job_id)
                .filter(stale_filter)
                .first()
            )
            if job is None:
                continue
            err = RuntimeError(
                "Proses analisis terhenti karena gangguan worker server. Kuota Anda dikembalikan otomatis."
            )
            fail_and_refund_job(job, err, context_label="Stale job recovery")
            recovered += 1
    return recovered


@shared_task
def cleanup_expired_assets() -> int:
    """Delete on-disk job asset folders past 30-day retention while preserving DB metadata."""
    now = timezone.now()
    storage_root = Path(settings.PRIVATE_STORAGE_ROOT)
    has_assets_filter = (
        ~Q(raw_csv_path="")
        | Q(clean_csv_path__isnull=False)
        | Q(labeled_csv_path__isnull=False)
        | Q(chart_dist_png_path__isnull=False)
        | Q(wordcloud_png_path__isnull=False)
    )
    expired_jobs = AnalysisJob.objects.filter(
        assets_expired_at__isnull=False,
        assets_expired_at__lte=now,
    ).filter(has_assets_filter)

    cleaned_count = 0
    for job in expired_jobs:
        job_dir = storage_root / str(job.id)
        dir_exists = job_dir.exists()
        has_paths = any(getattr(job, field_name) for field_name in ASSET_PATH_FIELDS)
        if not dir_exists and not has_paths:
            continue

        if dir_exists:
            shutil.rmtree(job_dir)

        job.raw_csv_path = ""
        job.clean_csv_path = None
        job.labeled_csv_path = None
        job.chart_dist_png_path = None
        job.wordcloud_png_path = None
        job.save(update_fields=list(ASSET_PATH_FIELDS))
        cleaned_count += 1

    return cleaned_count

import uuid
from datetime import timedelta

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone


def _make_raw_comment(comment_id: str, text: str, rating: int | None = None) -> dict:
    return {
        "comment_id": comment_id,
        "author": f"User {comment_id}",
        "text": text,
        "like_count": 3,
        "published_at": "2026-12-01T10:00:00Z",
        "rating": rating,
    }


def _create_dummy_job_files(storage_root, job) -> dict[str, str]:
    job_dir = storage_root / str(job.id)
    job_dir.mkdir(parents=True, exist_ok=True)
    rel_paths = {
        "raw_csv_path": f"{job.id}/raw.csv",
        "clean_csv_path": f"{job.id}/clean.csv",
        "labeled_csv_path": f"{job.id}/labeled.csv",
        "chart_dist_png_path": f"{job.id}/chart_distribution.png",
        "wordcloud_png_path": f"{job.id}/wordcloud.png",
    }
    for field_name, rel_path in rel_paths.items():
        (storage_root / rel_path).write_bytes(b"dummy-content")
        setattr(job, field_name, rel_path)
    job.save(update_fields=list(rel_paths.keys()))
    return rel_paths


@pytest.mark.django_db
def test_run_analysis_job_happy_path(tmp_path, monkeypatch):
    from analyzer import tasks
    from analyzer.models import AnalysisJob
    from analyzer.nlp import MODEL_BENCHMARK_METADATA

    user = get_user_model().objects.create_user(
        username="happy_user",
        email="happy@example.com",
        free_trial_used=True,
        credit_balance=0,
    )
    job = AnalysisJob.objects.create(
        user=user,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Video Uji Sentimen",
        sort_order=AnalysisJob.SortOrder.NEWEST,
        quota_source=AnalysisJob.QuotaSource.CREDIT,
        max_comments=500,
    )
    assert isinstance(job.id, uuid.UUID)
    assert job.status == AnalysisJob.Status.QUEUED
    assert job.progress_percent == 0

    raw_records = [
        _make_raw_comment("c1", "Pelayanan aplikasi sangat bagus dan cepat sekali!"),
        _make_raw_comment("c2", "Fitur aplikasi biasa saja tapi cukup stabil."),
        _make_raw_comment("c3", "Sering error dan lambat saat dibuka."),
        _make_raw_comment("c4", "Pelayanan aplikasi sangat bagus dan cepat sekali!"),
        _make_raw_comment("c5", "https://spam.example.com @promo"),
    ]

    def fake_crawl_comments(*, platform, source_id, sort_order, max_comments, progress_cb=None):
        assert AnalysisJob.objects.get(pk=job.pk).status == AnalysisJob.Status.CRAWLING
        assert platform == "YOUTUBE"
        assert source_id == "dQw4w9WgXcQ"
        assert sort_order == "NEWEST"
        assert max_comments == 500
        if progress_cb is not None:
            progress_cb(3)
            progress_cb(5)
        return raw_records

    def fake_analyze_sentiment(clean_df):
        assert len(clean_df) == 3
        labeled_df = clean_df.copy()
        labeled_df["sentiment"] = ["Positif", "Netral", "Negatif"]
        labeled_df["confidence_score"] = [0.95, 0.78, 0.92]
        summary = {
            "counts": {"Positif": 1, "Netral": 1, "Negatif": 1},
            "percentages": {"Positif": 33.33, "Netral": 33.33, "Negatif": 33.33},
            "high_confidence_ratio": 66.67,
            "benchmark": dict(MODEL_BENCHMARK_METADATA),
            "top_keywords": [("aplikasi", 2), ("layan", 1), ("bagus", 1)],
        }
        return labeled_df, summary, 0.8833

    observed_statuses: list[str] = []
    orig_save = AnalysisJob.save

    def spy_save(self, *args, **kwargs):
        if self.pk == job.pk and (not observed_statuses or observed_statuses[-1] != self.status):
            observed_statuses.append(self.status)
        return orig_save(self, *args, **kwargs)

    monkeypatch.setattr(AnalysisJob, "save", spy_save)
    monkeypatch.setattr(tasks, "crawl_comments", fake_crawl_comments)
    monkeypatch.setattr(tasks, "analyze_sentiment", fake_analyze_sentiment)

    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path):
        result = tasks.run_analysis_job(str(job.id))

    assert result == AnalysisJob.Status.COMPLETED
    assert observed_statuses == [
        AnalysisJob.Status.PREPROCESSING,
        AnalysisJob.Status.LABELING,
        AnalysisJob.Status.GENERATING_ASSETS,
        AnalysisJob.Status.COMPLETED,
    ]

    job.refresh_from_db()
    assert job.status == AnalysisJob.Status.COMPLETED
    assert job.progress_percent == 100
    assert job.raw_count == 5
    assert job.duplicate_removed_count == 1
    assert job.empty_removed_count == 1
    assert job.clean_count == 3
    assert job.sentiment_summary["counts"] == {"Positif": 1, "Netral": 1, "Negatif": 1}
    assert job.avg_confidence == pytest.approx(0.8833)
    assert "Video Uji Sentimen" in job.bab4_summary
    assert job.error_message == ""
    assert job.refunded_at is None
    assert job.completed_at is not None
    assert job.assets_expired_at is not None
    assert abs((job.assets_expired_at - job.completed_at) - timedelta(days=30)) < timedelta(seconds=5)

    assert job.raw_csv_path == ""
    assert job.clean_csv_path is None
    assert job.wordcloud_png_path is None
    assert job.sentiment_summary.get("top_keywords_positive")
    assert job.sentiment_summary.get("top_keywords_negative")

    for path_value in (
        job.labeled_csv_path,
        job.chart_dist_png_path,
        job.wordcloud_pos_png_path,
        job.wordcloud_neg_png_path,
    ):
        assert path_value
        assert path_value.startswith(f"{job.id}/")
        assert (tmp_path / path_value).is_file()


@pytest.mark.django_db
@pytest.mark.parametrize("quota_source", ["CREDIT", "FREE"])
def test_run_analysis_job_zero_clean_comments_completes_without_refund(tmp_path, monkeypatch, quota_source):
    from analyzer import tasks
    from analyzer.models import AnalysisJob
    from billing.models import CreditLedger
    from billing.quota import reserve_quota_for_job

    user = get_user_model().objects.create_user(
        username=f"zero_clean_{quota_source.lower()}",
        email=f"zero_{quota_source.lower()}@example.com",
        free_trial_used=(quota_source == "CREDIT"),
        credit_balance=1 if quota_source == "CREDIT" else 0,
    )
    job_id = uuid.uuid4()
    reserved_source, max_comments = reserve_quota_for_job(
        user.id,
        preferred_source=quota_source,
        job_id=job_id,
    )
    job = AnalysisJob.objects.create(
        id=job_id,
        user=user,
        platform=AnalysisJob.Platform.PLAYSTORE,
        source_url="https://play.google.com/store/apps/details?id=com.example.app",
        source_id="com.example.app",
        source_title="Aplikasi Noise",
        sort_order=AnalysisJob.SortOrder.NEWEST,
        quota_source=reserved_source,
        max_comments=max_comments,
    )

    noise_records = [
        _make_raw_comment("n1", "https://spam.example.com"),
        _make_raw_comment("n2", "  @mention_only  "),
        _make_raw_comment("n3", "   \n\t  "),
    ]

    def fail_if_called(*args, **kwargs):
        raise AssertionError("analyze_sentiment must not be called when clean_count == 0")

    observed_statuses: list[str] = []
    orig_save = AnalysisJob.save

    def spy_save(self, *args, **kwargs):
        if self.pk == job.pk and (not observed_statuses or observed_statuses[-1] != self.status):
            observed_statuses.append(self.status)
        return orig_save(self, *args, **kwargs)

    def fake_zero_crawl(**kwargs):
        assert AnalysisJob.objects.get(pk=job.pk).status == AnalysisJob.Status.CRAWLING
        return noise_records

    monkeypatch.setattr(AnalysisJob, "save", spy_save)
    monkeypatch.setattr(tasks, "crawl_comments", fake_zero_crawl)
    monkeypatch.setattr(tasks, "analyze_sentiment", fail_if_called)

    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path):
        result = tasks.run_analysis_job(str(job.id))

    assert result == AnalysisJob.Status.COMPLETED
    assert AnalysisJob.Status.LABELING not in observed_statuses
    assert observed_statuses == [
        AnalysisJob.Status.PREPROCESSING,
        AnalysisJob.Status.GENERATING_ASSETS,
        AnalysisJob.Status.COMPLETED,
    ]

    job.refresh_from_db()
    assert job.status == AnalysisJob.Status.COMPLETED
    assert job.progress_percent == 100
    assert job.raw_count == 3
    assert job.empty_removed_count == 3
    assert job.clean_count == 0
    assert job.raw_csv_path == ""
    assert job.clean_csv_path is None
    assert job.labeled_csv_path == f"{job.id}/hasil_analisis.csv"
    assert (tmp_path / job.labeled_csv_path).is_file()
    assert job.chart_dist_png_path is None
    assert job.wordcloud_png_path is None
    assert job.wordcloud_pos_png_path is None
    assert job.wordcloud_neg_png_path is None
    assert job.sentiment_summary is None
    assert job.avg_confidence is None
    assert "hasil_analisis.csv" in job.bab4_summary
    assert job.refunded_at is None
    assert job.completed_at is not None
    assert job.assets_expired_at is not None

    user.refresh_from_db()
    if quota_source == "CREDIT":
        assert user.credit_balance == 0
    else:
        assert user.free_trial_used is True
    assert CreditLedger.objects.filter(user=user, job_id=job.id, reason="REFUND").count() == 0


@pytest.mark.django_db
def test_run_analysis_job_system_failure_triggers_auto_refund(tmp_path, monkeypatch):
    from analyzer import tasks
    from analyzer.models import AnalysisJob
    from billing.models import CreditLedger
    from billing.quota import refund_quota_for_job, reserve_quota_for_job

    monkeypatch.setattr(
        tasks,
        "crawl_comments",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("API down")),
    )

    credit_user = get_user_model().objects.create_user(
        username="fail_credit_user",
        email="fail_credit@example.com",
        free_trial_used=True,
        credit_balance=1,
    )
    credit_job_id = uuid.uuid4()
    reserve_quota_for_job(credit_user.id, preferred_source="CREDIT", job_id=credit_job_id)
    credit_job = AnalysisJob.objects.create(
        id=credit_job_id,
        user=credit_user,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Video Gagal",
        quota_source=AnalysisJob.QuotaSource.CREDIT,
        max_comments=3000,
    )

    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path):
        result = tasks.run_analysis_job(str(credit_job.id))

    assert result == AnalysisJob.Status.FAILED
    credit_job.refresh_from_db()
    assert credit_job.status == AnalysisJob.Status.FAILED
    assert "API down" in credit_job.error_message
    assert credit_job.refunded_at is not None

    credit_user.refresh_from_db()
    assert credit_user.credit_balance == 1
    refund_entries = CreditLedger.objects.filter(
        user=credit_user,
        job_id=credit_job.id,
        reason=CreditLedger.Reason.REFUND,
    )
    assert refund_entries.count() == 1
    assert refund_entries.first().delta == 1

    # Idempotency check: repeated refund attempt must not double-credit
    assert refund_quota_for_job(credit_user.id, "CREDIT", credit_job.id) is False
    credit_user.refresh_from_db()
    assert credit_user.credit_balance == 1

    free_user = get_user_model().objects.create_user(
        username="fail_free_user",
        email="fail_free@example.com",
        free_trial_used=False,
        credit_balance=0,
    )
    free_job_id = uuid.uuid4()
    reserve_quota_for_job(free_user.id, preferred_source="FREE", job_id=free_job_id)
    free_job = AnalysisJob.objects.create(
        id=free_job_id,
        user=free_user,
        platform=AnalysisJob.Platform.PLAYSTORE,
        source_url="https://play.google.com/store/apps/details?id=com.example.fail",
        source_id="com.example.fail",
        source_title="App Gagal",
        quota_source=AnalysisJob.QuotaSource.FREE,
        max_comments=500,
    )

    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path):
        free_result = tasks.run_analysis_job(str(free_job.id))

    assert free_result == AnalysisJob.Status.FAILED
    free_job.refresh_from_db()
    assert free_job.status == AnalysisJob.Status.FAILED
    assert "API down" in free_job.error_message
    assert free_job.refunded_at is not None

    free_user.refresh_from_db()
    assert free_user.free_trial_used is False
    assert (
        CreditLedger.objects.filter(
            user=free_user,
            job_id=free_job.id,
            reason=CreditLedger.Reason.REFUND,
            delta=0,
        ).count()
        == 1
    )


@pytest.mark.django_db
def test_no_daily_limit_for_credits_subscriptions_or_admins():
    from analyzer.models import AnalysisJob
    from billing.quota import reserve_quota_for_job

    sub_user = get_user_model().objects.create_user(
        username="sub_no_daily_limit",
        email="sub_nodaily@example.com",
        subscription_plan="MONTHLY",
        subscription_expires_at=timezone.now() + timedelta(days=10),
    )
    for _ in range(6):
        AnalysisJob.objects.create(
            user=sub_user,
            platform=AnalysisJob.Platform.YOUTUBE,
            source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            source_id="dQw4w9WgXcQ",
            source_title="Sub Job",
            quota_source=AnalysisJob.QuotaSource.SUBSCRIPTION,
            max_comments=5000,
            status=AnalysisJob.Status.COMPLETED,
        )

    assert reserve_quota_for_job(sub_user.id) == ("SUBSCRIPTION", 5000)

    admin_user = get_user_model().objects.create_user(
        username="super_admin_unlim",
        email="super_admin_unlim@example.com",
        is_staff=True,
        is_superuser=True,
        free_trial_used=True,
        credit_balance=0,
    )
    assert reserve_quota_for_job(admin_user.id) == ("ADMIN", 5000)


@pytest.mark.django_db
def test_cleanup_expired_assets_deletes_only_expired_files(tmp_path):
    from analyzer.models import AnalysisJob
    from analyzer.tasks import cleanup_expired_assets

    user = get_user_model().objects.create_user(
        username="cleanup_user",
        email="cleanup@example.com",
    )
    now = timezone.now()

    expired_job = AnalysisJob.objects.create(
        user=user,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Video Kedaluwarsa",
        quota_source=AnalysisJob.QuotaSource.FREE,
        max_comments=500,
        status=AnalysisJob.Status.COMPLETED,
        progress_percent=100,
        raw_count=10,
        clean_count=8,
        sentiment_summary={"counts": {"Positif": 5, "Netral": 2, "Negatif": 1}},
        avg_confidence=0.91,
        bab4_summary="Ringkasan Bab 4 tersimpan.",
        completed_at=now - timedelta(days=31),
        assets_expired_at=now - timedelta(hours=1),
    )
    _create_dummy_job_files(tmp_path, expired_job)

    active_job = AnalysisJob.objects.create(
        user=user,
        platform=AnalysisJob.Platform.PLAYSTORE,
        source_url="https://play.google.com/store/apps/details?id=com.example.active",
        source_id="com.example.active",
        source_title="App Aktif",
        quota_source=AnalysisJob.QuotaSource.CREDIT,
        max_comments=3000,
        status=AnalysisJob.Status.COMPLETED,
        progress_percent=100,
        raw_count=20,
        clean_count=15,
        sentiment_summary={"counts": {"Positif": 10, "Netral": 3, "Negatif": 2}},
        avg_confidence=0.89,
        bab4_summary="Ringkasan aktif.",
        completed_at=now - timedelta(days=20),
        assets_expired_at=now + timedelta(days=10),
    )
    active_paths = _create_dummy_job_files(tmp_path, active_job)

    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path):
        cleaned_count = cleanup_expired_assets()
        second_run_count = cleanup_expired_assets()

    assert cleaned_count == 1
    assert second_run_count == 0
    assert not (tmp_path / str(expired_job.id)).exists()

    expired_job.refresh_from_db()
    assert expired_job.raw_csv_path == ""
    assert expired_job.clean_csv_path is None
    assert expired_job.labeled_csv_path is None
    assert expired_job.chart_dist_png_path is None
    assert expired_job.wordcloud_png_path is None
    assert expired_job.status == AnalysisJob.Status.COMPLETED
    assert expired_job.bab4_summary == "Ringkasan Bab 4 tersimpan."
    assert expired_job.sentiment_summary == {"counts": {"Positif": 5, "Netral": 2, "Negatif": 1}}
    assert expired_job.avg_confidence == pytest.approx(0.91)

    active_job.refresh_from_db()
    assert (tmp_path / str(active_job.id)).exists()
    for field_name, rel_path in active_paths.items():
        assert getattr(active_job, field_name) == rel_path
        assert (tmp_path / rel_path).is_file()


def test_celery_beat_schedule_config():
    assert settings.CELERY_TIMEZONE == "Asia/Jakarta"
    assert hasattr(settings, "CELERY_BEAT_SCHEDULE")
    cleanup_entries = [
        entry
        for entry in settings.CELERY_BEAT_SCHEDULE.values()
        if entry.get("task") == "analyzer.tasks.cleanup_expired_assets"
    ]
    assert len(cleanup_entries) == 1
    schedule = cleanup_entries[0]["schedule"]
    assert schedule.hour == {3}
    assert schedule.minute == {0}

    recover_entries = [
        entry
        for entry in settings.CELERY_BEAT_SCHEDULE.values()
        if entry.get("task") == "analyzer.tasks.recover_stale_jobs"
    ]
    assert len(recover_entries) == 1


@pytest.mark.django_db
def test_run_analysis_job_redacts_sensitive_credentials_in_error_message(tmp_path, monkeypatch):
    from analyzer import tasks
    from analyzer.models import AnalysisJob

    user = get_user_model().objects.create_user(
        username="redact_user",
        email="redact@example.com",
        free_trial_used=False,
    )
    job = AnalysisJob.objects.create(
        user=user,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Video Error Redact",
        quota_source=AnalysisJob.QuotaSource.FREE,
        max_comments=500,
    )

    secret_literal = "AIzaLiteralSecret987654"
    leaked_exc = RuntimeError(
        "HttpError 403 when requesting "
        "https://www.googleapis.com/youtube/v3/commentThreads"
        "?part=snippet&key=AIzaQueryKey111&api_key=ApiKey222&token=Tok333"
        "&secret=Sec444&access_token=Acc555&primary_key=keep_me "
        f'returned "API key {secret_literal} not valid"'
    )
    monkeypatch.setattr(
        tasks,
        "crawl_comments",
        lambda **kwargs: (_ for _ in ()).throw(leaked_exc),
    )

    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path, YOUTUBE_API_KEY=secret_literal):
        result = tasks.run_analysis_job(str(job.id))

    assert result == AnalysisJob.Status.FAILED
    job.refresh_from_db()
    for secret_val in (
        "AIzaQueryKey111",
        "ApiKey222",
        "Tok333",
        "Sec444",
        "Acc555",
        secret_literal,
    ):
        assert secret_val not in job.error_message

    assert "key=[REDACTED]" in job.error_message
    assert "api_key=[REDACTED]" in job.error_message
    assert "token=[REDACTED]" in job.error_message
    assert "secret=[REDACTED]" in job.error_message
    assert "access_token=[REDACTED]" in job.error_message
    assert "primary_key=keep_me" in job.error_message

    with override_settings(YOUTUBE_API_KEY=""):
        formatted = tasks._format_error_message(RuntimeError("Clean network timeout"))
    assert formatted == "RuntimeError: Clean network timeout"


@pytest.mark.django_db
def test_run_analysis_job_ignores_non_queued_terminal_jobs(tmp_path, monkeypatch):
    from analyzer import tasks
    from analyzer.models import AnalysisJob

    user = get_user_model().objects.create_user(
        username="terminal_guard_user",
        email="terminal_guard@example.com",
        credit_balance=1,
    )
    now = timezone.now()
    fixed_completed_at = now - timedelta(hours=2)
    fixed_expired_at = fixed_completed_at + timedelta(days=30)
    fixed_refunded_at = now - timedelta(hours=1)

    completed_job = AnalysisJob.objects.create(
        user=user,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Already Completed",
        quota_source=AnalysisJob.QuotaSource.CREDIT,
        max_comments=3000,
        status=AnalysisJob.Status.COMPLETED,
        progress_percent=100,
        bab4_summary="Existing summary",
        raw_csv_path="existing/raw.csv",
        completed_at=fixed_completed_at,
        assets_expired_at=fixed_expired_at,
    )
    failed_job = AnalysisJob.objects.create(
        user=user,
        platform=AnalysisJob.Platform.PLAYSTORE,
        source_url="https://play.google.com/store/apps/details?id=com.example.failed",
        source_id="com.example.failed",
        source_title="Already Failed",
        quota_source=AnalysisJob.QuotaSource.CREDIT,
        max_comments=3000,
        status=AnalysisJob.Status.FAILED,
        progress_percent=10,
        error_message="Prior failure",
        refunded_at=fixed_refunded_at,
    )

    def fail_if_called(*args, **kwargs):
        raise AssertionError("Pipeline/refund must not run for non-QUEUED jobs")

    monkeypatch.setattr(tasks, "crawl_comments", fail_if_called)
    monkeypatch.setattr(tasks, "analyze_sentiment", fail_if_called)
    monkeypatch.setattr(tasks, "refund_quota_for_job", fail_if_called)

    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path):
        assert tasks.run_analysis_job(str(completed_job.id)) == AnalysisJob.Status.COMPLETED
        assert tasks.run_analysis_job(str(failed_job.id)) == AnalysisJob.Status.FAILED

    completed_job.refresh_from_db()
    assert completed_job.status == AnalysisJob.Status.COMPLETED
    assert completed_job.progress_percent == 100
    assert completed_job.bab4_summary == "Existing summary"
    assert completed_job.raw_csv_path == "existing/raw.csv"
    assert completed_job.completed_at == fixed_completed_at
    assert completed_job.assets_expired_at == fixed_expired_at
    assert completed_job.refunded_at is None

    failed_job.refresh_from_db()
    assert failed_job.status == AnalysisJob.Status.FAILED
    assert failed_job.progress_percent == 10
    assert failed_job.error_message == "Prior failure"
    assert failed_job.refunded_at == fixed_refunded_at
    assert failed_job.completed_at is None


@pytest.mark.django_db
def test_run_analysis_job_zero_raw_comments_marks_failed_and_auto_refunds(tmp_path, monkeypatch):
    from analyzer import tasks
    from analyzer.models import AnalysisJob
    from billing.models import CreditLedger
    from billing.quota import reserve_quota_for_job

    user = get_user_model().objects.create_user(
        username="zero_raw_user",
        email="zero_raw@example.com",
        free_trial_used=True,
        credit_balance=1,
    )
    job_id = uuid.uuid4()
    reserve_quota_for_job(user.id, preferred_source="CREDIT", job_id=job_id)
    job = AnalysisJob.objects.create(
        id=job_id,
        user=user,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Video Kosong Crawl",
        quota_source=AnalysisJob.QuotaSource.CREDIT,
        max_comments=3000,
    )

    def fail_if_called(*args, **kwargs):
        raise AssertionError("preprocess/analyze must not run when crawl returns 0 comments")

    monkeypatch.setattr(tasks, "crawl_comments", lambda **kwargs: [])
    monkeypatch.setattr(tasks, "preprocess_comments", fail_if_called)
    monkeypatch.setattr(tasks, "analyze_sentiment", fail_if_called)

    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path):
        result = tasks.run_analysis_job(str(job.id))

    assert result == AnalysisJob.Status.FAILED
    job.refresh_from_db()
    assert job.status == AnalysisJob.Status.FAILED
    assert "Tidak ada komentar yang berhasil ditarik dari sumber target." in job.error_message
    assert job.refunded_at is not None

    user.refresh_from_db()
    assert user.credit_balance == 1
    assert (
        CreditLedger.objects.filter(
            user=user,
            job_id=job.id,
            reason=CreditLedger.Reason.REFUND,
            delta=1,
        ).count()
        == 1
    )


@pytest.mark.django_db
def test_run_analysis_job_soft_time_limit_triggers_auto_refund(tmp_path, monkeypatch):
    from celery.exceptions import SoftTimeLimitExceeded

    from analyzer import tasks
    from analyzer.models import AnalysisJob
    from billing.quota import reserve_quota_for_job

    user = get_user_model().objects.create_user(
        username="timeout_user",
        email="timeout@example.com",
        free_trial_used=True,
        credit_balance=1,
    )
    job_id = uuid.uuid4()
    reserve_quota_for_job(user.id, preferred_source="CREDIT", job_id=job_id)
    job = AnalysisJob.objects.create(
        id=job_id,
        user=user,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Video Timeout",
        quota_source=AnalysisJob.QuotaSource.CREDIT,
        max_comments=3000,
    )

    def raise_soft_timeout(**kwargs):
        raise SoftTimeLimitExceeded()

    monkeypatch.setattr(tasks, "crawl_comments", raise_soft_timeout)

    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path):
        result = tasks.run_analysis_job(str(job.id))

    assert result == AnalysisJob.Status.FAILED
    job.refresh_from_db()
    assert job.status == AnalysisJob.Status.FAILED
    assert "batas waktu maksimum" in job.error_message.lower()
    assert job.refunded_at is not None
    user.refresh_from_db()
    assert user.credit_balance == 1


@pytest.mark.django_db
def test_recover_stale_jobs_fails_and_refunds_only_stale_active_jobs():
    from analyzer.models import AnalysisJob
    from analyzer.tasks import recover_stale_jobs
    from billing.quota import reserve_quota_for_job

    user = get_user_model().objects.create_user(
        username="stale_owner",
        email="stale_owner@example.com",
        free_trial_used=True,
        credit_balance=2,
    )
    stale_id = uuid.uuid4()
    fresh_id = uuid.uuid4()
    reserve_quota_for_job(user.id, preferred_source="CREDIT", job_id=stale_id)
    reserve_quota_for_job(user.id, preferred_source="CREDIT", job_id=fresh_id)
    user.refresh_from_db()
    assert user.credit_balance == 0

    stale_job = AnalysisJob.objects.create(
        id=stale_id,
        user=user,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Job Stuck",
        quota_source=AnalysisJob.QuotaSource.CREDIT,
        max_comments=3000,
        status=AnalysisJob.Status.LABELING,
        progress_percent=65,
    )
    AnalysisJob.objects.filter(pk=stale_job.pk).update(
        updated_at=timezone.now() - timedelta(minutes=45)
    )

    fresh_job = AnalysisJob.objects.create(
        id=fresh_id,
        user=user,
        platform=AnalysisJob.Platform.PLAYSTORE,
        source_url="https://play.google.com/store/apps/details?id=com.example.fresh",
        source_id="com.example.fresh",
        source_title="Job Fresh",
        quota_source=AnalysisJob.QuotaSource.CREDIT,
        max_comments=3000,
        status=AnalysisJob.Status.CRAWLING,
        progress_percent=20,
    )

    recovered = recover_stale_jobs(stale_minutes=30)
    assert recovered == 1

    stale_job.refresh_from_db()
    assert stale_job.status == AnalysisJob.Status.FAILED
    assert stale_job.refunded_at is not None
    assert "terhenti" in stale_job.error_message.lower()

    fresh_job.refresh_from_db()
    assert fresh_job.status == AnalysisJob.Status.CRAWLING
    assert fresh_job.refunded_at is None

    user.refresh_from_db()
    assert user.credit_balance == 1

    # Queued job waiting 45m stays QUEUED (grace is 90m); queued job at 95m recovers
    q_recent = AnalysisJob.objects.create(
        user=user,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Queued 45m",
        quota_source=AnalysisJob.QuotaSource.ADMIN,
        max_comments=5000,
        status=AnalysisJob.Status.QUEUED,
    )
    q_old = AnalysisJob.objects.create(
        user=user,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Queued 95m",
        quota_source=AnalysisJob.QuotaSource.ADMIN,
        max_comments=5000,
        status=AnalysisJob.Status.QUEUED,
    )
    AnalysisJob.objects.filter(pk=q_recent.pk).update(updated_at=timezone.now() - timedelta(minutes=45))
    AnalysisJob.objects.filter(pk=q_old.pk).update(updated_at=timezone.now() - timedelta(minutes=95))

    assert recover_stale_jobs(stale_minutes=30, queued_stale_minutes=90) == 1
    q_recent.refresh_from_db()
    q_old.refresh_from_db()
    assert q_recent.status == AnalysisJob.Status.QUEUED
    assert q_old.status == AnalysisJob.Status.FAILED



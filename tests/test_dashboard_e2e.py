import uuid

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings

from analyzer.models import AnalysisJob
from analyzer.nlp import MODEL_BENCHMARK_METADATA
from analyzer.validators import TargetProbeResult
from billing.models import CreditLedger


def _make_user(username: str, **kwargs):
    defaults = {"email": f"{username}@example.com"}
    defaults.update(kwargs)
    return get_user_model().objects.create_user(username=username, **defaults)


@pytest.mark.django_db
def test_unauthenticated_sees_public_landing_and_protected_routes_redirect(client):
    landing_resp = client.get("/")
    assert landing_resp.status_code == 200
    landing_html = landing_resp.content.decode("utf-8")
    assert "ApaKataPublik" in landing_html
    assert "Coba 1x Gratis dengan Google" in landing_html
    assert "Paket Riset" in landing_html
    assert "Paket Pro" in landing_html
    assert "QRIS" in landing_html
    assert "doku" not in landing_html.lower()
    assert "harga" not in landing_html.lower()

    for path in ("/history/", "/jobs/create/", "/langganan/"):
        resp = client.get(path)
        assert resp.status_code == 302
        assert "/accounts/login/" in resp["Location"]

    post_resp = client.post("/jobs/create/", {"source_url": "https://youtu.be/dQw4w9WgXcQ"})
    assert post_resp.status_code == 302
    assert "/accounts/login/" in post_resp["Location"]


@pytest.mark.django_db
def test_validate_invalid_url_returns_error_without_deducting_quota(client):
    cache.clear()
    user = _make_user("val_invalid")
    client.force_login(user)

    resp = client.post(
        "/validate/",
        {"source_url": "http://127.0.0.1/admin", "sort_order": "NEWEST"},
    )
    assert resp.status_code == 200
    body = resp.content.decode("utf-8")
    assert "Domain URL tidak diizinkan" in body

    # Also submitting invalid URL directly to /jobs/create/ must NOT deduct quota
    create_resp = client.post(
        "/jobs/create/",
        {"source_url": "http://169.254.169.254/latest/meta-data", "sort_order": "NEWEST"},
        follow=True,
    )
    assert create_resp.status_code == 200

    user.refresh_from_db()
    assert user.free_trial_used is False
    assert user.credit_balance == 0
    assert AnalysisJob.objects.filter(user=user).count() == 0


@pytest.mark.django_db
def test_create_job_happy_path_reserves_quota_and_dispatches_task(client, monkeypatch):
    cache.clear()
    from dashboard import views as dashboard_views

    user = _make_user("create_happy")
    client.force_login(user)

    def fake_probe(url, sort_order="NEWEST"):
        return TargetProbeResult(
            valid=True,
            platform="YOUTUBE",
            source_id="dQw4w9WgXcQ",
            title="Video Uji Sentimen Publik",
            error_message=None,
        )

    dispatched_ids = []
    monkeypatch.setattr(dashboard_views, "probe_target_availability", fake_probe)
    monkeypatch.setattr(dashboard_views.run_analysis_job, "delay", lambda jid: dispatched_ids.append(jid))

    resp = client.post(
        "/jobs/create/",
        {
            "source_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "sort_order": "NEWEST",
        },
    )
    assert resp.status_code == 302

    job = AnalysisJob.objects.get(user=user)
    assert resp["Location"] == f"/jobs/{job.id}/"
    assert job.platform == AnalysisJob.Platform.YOUTUBE
    assert job.source_id == "dQw4w9WgXcQ"
    assert job.source_title == "Video Uji Sentimen Publik"
    assert job.sort_order == AnalysisJob.SortOrder.NEWEST
    assert job.quota_source == AnalysisJob.QuotaSource.FREE
    assert job.max_comments == 500
    assert job.status == AnalysisJob.Status.QUEUED
    assert dispatched_ids == [str(job.id)]

    user.refresh_from_db()
    assert user.free_trial_used is True


@pytest.mark.django_db
def test_create_job_respects_explicit_credit_choice_when_both_available(client, monkeypatch):
    cache.clear()
    from dashboard import views as dashboard_views

    user = _make_user("both_quota", free_trial_used=False, credit_balance=1)
    client.force_login(user)

    home_resp = client.get("/")
    assert home_resp.status_code == 200
    home_html = home_resp.content.decode("utf-8")
    assert 'name="preferred_source"' in home_html
    assert 'value="FREE"' in home_html
    assert 'value="CREDIT"' in home_html

    monkeypatch.setattr(
        dashboard_views,
        "probe_target_availability",
        lambda url, sort_order="NEWEST": TargetProbeResult(
            valid=True,
            platform="PLAYSTORE",
            source_id="com.contoh.app",
            title="Aplikasi Contoh",
            error_message=None,
        ),
    )
    dispatched = []
    monkeypatch.setattr(dashboard_views.run_analysis_job, "delay", lambda jid: dispatched.append(jid))

    resp = client.post(
        "/jobs/create/",
        {
            "source_url": "https://play.google.com/store/apps/details?id=com.contoh.app",
            "sort_order": "RELEVANT",
            "preferred_source": "CREDIT",
        },
    )
    assert resp.status_code == 302

    job = AnalysisJob.objects.get(user=user)
    assert job.quota_source == AnalysisJob.QuotaSource.CREDIT
    assert job.max_comments == 5000
    assert job.sort_order == AnalysisJob.SortOrder.RELEVANT
    assert dispatched == [str(job.id)]

    user.refresh_from_db()
    assert user.credit_balance == 0
    assert user.free_trial_used is False
    assert CreditLedger.objects.filter(
        user=user,
        job_id=job.id,
        reason=CreditLedger.Reason.CONSUME,
        delta=-1,
    ).exists()


@pytest.mark.django_db
def test_create_job_without_quota_redirects_to_langganan(client, monkeypatch):
    cache.clear()
    from dashboard import views as dashboard_views

    user = _make_user("no_quota", free_trial_used=True, credit_balance=0)
    client.force_login(user)

    monkeypatch.setattr(
        dashboard_views,
        "probe_target_availability",
        lambda url, sort_order="NEWEST": TargetProbeResult(
            valid=True,
            platform="YOUTUBE",
            source_id="dQw4w9WgXcQ",
            title="Video Valid",
            error_message=None,
        ),
    )

    resp = client.post(
        "/jobs/create/",
        {"source_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "sort_order": "NEWEST"},
    )
    assert resp.status_code == 302
    assert resp["Location"] == "/langganan/"
    assert AnalysisJob.objects.filter(user=user).count() == 0

    followed = client.get(resp["Location"])
    assert followed.status_code == 200
    assert "Kuota habis" in followed.content.decode("utf-8")


@pytest.mark.django_db
def test_anti_idor_blocks_other_user_from_detail_status_and_downloads(client, tmp_path):
    user_a = _make_user("owner_a")
    user_b = _make_user("intruder_b")

    job = AnalysisJob.objects.create(
        user=user_a,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Privasi Pengguna A",
        quota_source=AnalysisJob.QuotaSource.FREE,
        max_comments=500,
        status=AnalysisJob.Status.COMPLETED,
        progress_percent=100,
        raw_count=10,
        clean_count=8,
        raw_csv_path="",
    )

    job_dir = tmp_path / str(job.id)
    job_dir.mkdir(parents=True, exist_ok=True)
    raw_file = job_dir / "raw.csv"
    raw_file.write_bytes(b"\xef\xbb\xbfcomment_id,text\n1,rahasia\n")
    job.raw_csv_path = f"{job.id}/raw.csv"
    job.save(update_fields=["raw_csv_path"])

    client.force_login(user_b)
    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path):
        assert client.get(f"/jobs/{job.id}/").status_code == 404
        assert client.get(f"/jobs/{job.id}/status/").status_code == 404
        assert client.get(f"/jobs/{job.id}/download/raw_csv/").status_code == 404
        assert client.get(f"/history/").status_code == 200
        assert str(job.id) not in client.get("/history/").content.decode("utf-8")


@pytest.mark.django_db
def test_download_asset_serves_private_file_for_owner_and_404_when_missing(client, tmp_path):
    owner = _make_user("dl_owner")
    job = AnalysisJob.objects.create(
        user=owner,
        platform=AnalysisJob.Platform.PLAYSTORE,
        source_url="https://play.google.com/store/apps/details?id=com.example.app",
        source_id="com.example.app",
        source_title="App Uji",
        quota_source=AnalysisJob.QuotaSource.CREDIT,
        max_comments=3000,
        status=AnalysisJob.Status.COMPLETED,
        progress_percent=100,
        raw_count=3,
        clean_count=2,
    )

    job_dir = tmp_path / str(job.id)
    job_dir.mkdir(parents=True, exist_ok=True)
    csv_bytes = b"\xef\xbb\xbfcomment_id,author,text\nc1,Budi,Bagus sekali\n"
    png_bytes = b"\x89PNG\r\n\x1a\nfake-chart-bytes"
    (job_dir / "raw.csv").write_bytes(csv_bytes)
    (job_dir / "chart_distribution.png").write_bytes(png_bytes)

    job.raw_csv_path = f"{job.id}/raw.csv"
    job.chart_dist_png_path = f"{job.id}/chart_distribution.png"
    job.clean_csv_path = None
    job.labeled_csv_path = f"{job.id}/missing_labeled.csv"
    job.save()

    outside_secret = tmp_path.parent / "secret_outside.txt"
    outside_secret.write_text("SECRET", encoding="utf-8")

    client.force_login(owner)
    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path):
        resp_csv = client.get(f"/jobs/{job.id}/download/raw_csv/")
        assert resp_csv.status_code == 200
        assert resp_csv["Content-Disposition"].startswith("attachment;")
        content_csv = b"".join(resp_csv.streaming_content)
        resp_csv.close()
        assert content_csv == csv_bytes

        resp_png = client.get(f"/jobs/{job.id}/download/chart_dist_png/")
        assert resp_png.status_code == 200
        assert resp_png["Content-Disposition"].startswith("attachment;")
        content_png = b"".join(resp_png.streaming_content)
        resp_png.close()
        assert content_png == png_bytes

        assert client.get(f"/jobs/{job.id}/download/clean_csv/").status_code == 404
        assert client.get(f"/jobs/{job.id}/download/labeled_csv/").status_code == 404
        assert client.get(f"/jobs/{job.id}/download/unknown_type/").status_code == 404

        job.wordcloud_png_path = "../secret_outside.txt"
        job.save(update_fields=["wordcloud_png_path"])
        assert client.get(f"/jobs/{job.id}/download/wordcloud_png/").status_code == 404


@pytest.mark.django_db
def test_job_detail_handles_zero_clean_comments_gracefully(client):
    owner = _make_user("zero_clean")
    job = AnalysisJob.objects.create(
        user=owner,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Video Spam Only",
        quota_source=AnalysisJob.QuotaSource.FREE,
        max_comments=500,
        status=AnalysisJob.Status.COMPLETED,
        progress_percent=100,
        raw_count=12,
        duplicate_removed_count=7,
        empty_removed_count=5,
        clean_count=0,
        sentiment_summary=None,
        avg_confidence=None,
        bab4_summary="Seluruh komentar tereliminasi dan raw.csv tetap tersedia.",
        raw_csv_path=f"{uuid.uuid4()}/raw.csv",
        clean_csv_path=None,
        labeled_csv_path=None,
        chart_dist_png_path=None,
        wordcloud_png_path=None,
    )

    client.force_login(owner)
    resp = client.get(f"/jobs/{job.id}/")
    assert resp.status_code == 200
    html = resp.content.decode("utf-8")
    assert "0 komentar bersih" in html.lower() or "tidak ada komentar valid" in html.lower()
    assert f"/jobs/{job.id}/download/raw_csv/" in html
    assert f"/jobs/{job.id}/download/labeled_csv/" not in html
    assert f"/jobs/{job.id}/download/chart_dist_png/" not in html
    assert f"/jobs/{job.id}/download/wordcloud_png/" not in html


@pytest.mark.django_db
def test_job_detail_completed_renders_chart_benchmark_and_bab4(client):
    owner = _make_user("completed_view")
    job = AnalysisJob.objects.create(
        user=owner,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Analisis Kebijakan Publik",
        quota_source=AnalysisJob.QuotaSource.FREE,
        max_comments=500,
        status=AnalysisJob.Status.COMPLETED,
        progress_percent=100,
        raw_count=120,
        duplicate_removed_count=15,
        empty_removed_count=5,
        clean_count=100,
        sentiment_summary={
            "counts": {"Positif": 60, "Netral": 25, "Negatif": 15},
            "percentages": {"Positif": 60.0, "Netral": 25.0, "Negatif": 15.0},
            "high_confidence_ratio": 84.5,
            "benchmark": dict(MODEL_BENCHMARK_METADATA),
            "top_keywords": [("bagus", 30), ("kebijakan", 20)],
            "top_keywords_positive": [("bagus", 30), ("manfaat", 18)],
            "top_keywords_negative": [("lambat", 12), ("keluhan", 8)],
            "top_phrases_positive": [("sangat bermanfaat bagi masyarakat", 14)],
            "top_phrases_negative": [("kebijakan tidak jelas", 9)],
            "representative_comments": [
                {
                    "sentiment": "Positif",
                    "text": "Kebijakannya sangat bermanfaat bagi masyarakat luas.",
                    "confidence_score": 0.9612,
                }
            ],
        },
        avg_confidence=0.8912,
        bab4_summary="Ringkasan hasil analisis sentimen siap salin.",
        raw_csv_path="",
        clean_csv_path=None,
        labeled_csv_path=f"{uuid.uuid4()}/hasil_analisis.csv",
        chart_dist_png_path=f"{uuid.uuid4()}/chart_distribution.png",
        wordcloud_png_path=None,
        wordcloud_pos_png_path=f"{uuid.uuid4()}/wordcloud_positive.png",
        wordcloud_neg_png_path=f"{uuid.uuid4()}/wordcloud_negative.png",
    )

    client.force_login(owner)
    resp = client.get(f"/jobs/{job.id}/")
    assert resp.status_code == 200
    html = resp.content.decode("utf-8")
    assert "93,20%" in html
    assert "91,02%" in html
    assert "89,12%" in html or "0.8912" in html
    assert "Ringkasan hasil analisis sentimen siap salin." in html
    assert "Salin Ringkasan" in html
    assert "Draf Bab III (Metodologi)" in html
    assert "Draf Bab IV (Hasil &amp; Pembahasan)" in html
    assert "Wilie" in html
    assert "Adriani" in html
    assert "Kebijakannya sangat bermanfaat bagi masyarakat luas." in html
    assert "Ringkasan Hasil Siap Salin (Bab 4)" not in html
    assert "Kata Kunci Komentar Positif" in html
    assert "Kata Kunci Komentar Negatif" in html
    assert "Frasa Komentar Positif" in html
    assert "Frasa Komentar Negatif" in html
    assert "sangat bermanfaat bagi masyarakat" in html
    assert "kebijakan tidak jelas" in html
    assert f"/jobs/{job.id}/download/full_csv/" in html
    assert f"/jobs/{job.id}/download/raw_csv/" not in html
    assert f"/jobs/{job.id}/download/clean_csv/" not in html
    assert f"/jobs/{job.id}/download/chart_dist_png/" in html
    assert f"/jobs/{job.id}/download/wordcloud_pos_png/" in html
    assert f"/jobs/{job.id}/download/wordcloud_neg_png/" in html

    status_resp = client.get(f"/jobs/{job.id}/status/")
    assert status_resp.status_code == 200
    assert 'every 3s' not in status_resp.content.decode("utf-8")


@pytest.mark.django_db
def test_validate_endpoint_rate_limited(client, monkeypatch):
    cache.clear()
    from dashboard import views as dashboard_views

    user = _make_user("rl_user")
    client.force_login(user)

    monkeypatch.setattr(
        dashboard_views,
        "probe_target_availability",
        lambda url, sort_order="NEWEST": TargetProbeResult(
            valid=True,
            platform="YOUTUBE",
            source_id="dQw4w9WgXcQ",
            title="Video RL",
            error_message=None,
        ),
    )

    for _ in range(15):
        resp = client.post(
            "/validate/",
            {"source_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "sort_order": "NEWEST"},
        )
        assert resp.status_code == 200

    blocked = client.post(
        "/validate/",
        {"source_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "sort_order": "NEWEST"},
    )
    assert blocked.status_code in (403, 429)


@pytest.mark.django_db
def test_create_job_endpoint_rate_limited(client, monkeypatch):
    cache.clear()
    from dashboard import views as dashboard_views

    user = _make_user("rl_create_user", free_trial_used=True, credit_balance=0)
    client.force_login(user)

    monkeypatch.setattr(
        dashboard_views,
        "probe_target_availability",
        lambda url, sort_order="NEWEST": TargetProbeResult(
            valid=True,
            platform="YOUTUBE",
            source_id="dQw4w9WgXcQ",
            title="Video RL",
            error_message=None,
        ),
    )

    for _ in range(10):
        resp = client.post(
            "/jobs/create/",
            {"source_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "sort_order": "NEWEST"},
        )
        assert resp.status_code == 302

    blocked = client.post(
        "/jobs/create/",
        {"source_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "sort_order": "NEWEST"},
    )
    assert blocked.status_code in (403, 429)


@pytest.mark.django_db
def test_legal_pages_public_and_nav_uses_langganan(client):
    terms_resp = client.get("/terms/")
    assert terms_resp.status_code == 200
    terms_html = terms_resp.content.decode("utf-8")
    assert "Syarat" in terms_html
    assert "doku" not in terms_html.lower()
    assert "harga" not in terms_html.lower()

    privacy_resp = client.get("/privacy/")
    assert privacy_resp.status_code == 200
    privacy_html = privacy_resp.content.decode("utf-8")
    assert "Privasi" in privacy_html
    assert "doku" not in privacy_html.lower()
    assert "harga" not in privacy_html.lower()

    user = _make_user("nav_user")
    client.force_login(user)
    home_resp = client.get("/")
    assert home_resp.status_code == 200
    home_html = home_resp.content.decode("utf-8")
    assert "Analisis" in home_html
    assert "Riwayat" in home_html
    assert "Langganan" in home_html
    assert "Extract Comment &amp; Analysis" in home_html or "Extract Comment & Analysis" in home_html
    assert "w-full" in home_html
    assert "Yang Akan Anda Dapatkan" in home_html
    assert "/accounts/logout/" in home_html
    assert "doku" not in home_html.lower()
    assert "harga" not in home_html.lower()


@pytest.mark.django_db
def test_active_job_polls_every_3s_and_history_lists_user_jobs(client):
    owner = _make_user("poll_owner")
    other = _make_user("poll_other")

    active_job = AnalysisJob.objects.create(
        user=owner,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Video Sedang Diproses",
        quota_source=AnalysisJob.QuotaSource.FREE,
        max_comments=500,
        status=AnalysisJob.Status.CRAWLING,
        progress_percent=25,
    )
    AnalysisJob.objects.create(
        user=other,
        platform=AnalysisJob.Platform.PLAYSTORE,
        source_url="https://play.google.com/store/apps/details?id=com.other.app",
        source_id="com.other.app",
        source_title="App Milik Orang Lain",
        quota_source=AnalysisJob.QuotaSource.FREE,
        max_comments=500,
        status=AnalysisJob.Status.COMPLETED,
        progress_percent=100,
    )

    client.force_login(owner)
    detail_resp = client.get(f"/jobs/{active_job.id}/")
    assert detail_resp.status_code == 200
    detail_html = detail_resp.content.decode("utf-8")
    assert f'/jobs/{active_job.id}/status/' in detail_html
    assert 'every 3s' in detail_html

    status_resp = client.get(f"/jobs/{active_job.id}/status/")
    assert status_resp.status_code == 200
    status_html = status_resp.content.decode("utf-8")
    assert 'every 3s' in status_html
    assert "25%" in status_html

    history_resp = client.get("/history/")
    assert history_resp.status_code == 200
    history_html = history_resp.content.decode("utf-8")
    assert "Video Sedang Diproses" in history_html
    assert "App Milik Orang Lain" not in history_html


@pytest.mark.django_db
def test_create_job_broker_failure_marks_failed_refunds_quota_and_redirects(client, monkeypatch):
    cache.clear()
    from dashboard import views as dashboard_views

    user = _make_user("broker_fail_user", free_trial_used=True, credit_balance=1)
    client.force_login(user)

    monkeypatch.setattr(
        dashboard_views,
        "probe_target_availability",
        lambda url, sort_order="NEWEST": TargetProbeResult(
            valid=True,
            platform="YOUTUBE",
            source_id="dQw4w9WgXcQ",
            title="Video Broker Fail",
            error_message=None,
        ),
    )

    def raise_broker_error(_job_id):
        raise RuntimeError("Redis down")

    monkeypatch.setattr(dashboard_views.run_analysis_job, "delay", raise_broker_error)

    resp = client.post(
        "/jobs/create/",
        {
            "source_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "sort_order": "NEWEST",
        },
    )
    assert resp.status_code == 302

    job = AnalysisJob.objects.get(user=user)
    assert resp["Location"] == f"/jobs/{job.id}/"
    assert job.status == AnalysisJob.Status.FAILED
    assert "Redis down" in job.error_message
    assert job.refunded_at is not None

    user.refresh_from_db()
    assert user.credit_balance == 1
    assert CreditLedger.objects.filter(
        user=user,
        job_id=job.id,
        reason=CreditLedger.Reason.CONSUME,
        delta=-1,
    ).exists()
    assert CreditLedger.objects.filter(
        user=user,
        job_id=job.id,
        reason=CreditLedger.Reason.REFUND,
        delta=1,
    ).exists()

    detail_resp = client.get(resp["Location"])
    assert detail_resp.status_code == 200
    detail_html = detail_resp.content.decode("utf-8")
    assert "dikembalikan" in detail_html.lower()


@pytest.mark.django_db
def test_create_job_fails_closed_on_invalid_url_even_if_probe_passes(client, monkeypatch):
    cache.clear()
    from dashboard import views as dashboard_views

    user = _make_user("fail_closed_url_user", free_trial_used=False, credit_balance=0)
    client.force_login(user)

    monkeypatch.setattr(
        dashboard_views,
        "probe_target_availability",
        lambda url, sort_order="NEWEST": TargetProbeResult(
            valid=True,
            platform="YOUTUBE",
            source_id="dQw4w9WgXcQ",
            title="Spoofed Probe",
            error_message=None,
        ),
    )

    resp = client.post(
        "/jobs/create/",
        {"source_url": "javascript:alert(1)", "sort_order": "NEWEST"},
    )
    assert resp.status_code == 302
    assert resp["Location"] == "/"
    assert AnalysisJob.objects.filter(user=user).count() == 0

    user.refresh_from_db()
    assert user.free_trial_used is False


@pytest.mark.django_db
def test_job_detail_safe_source_url_rejects_javascript_uri(client):
    owner = _make_user("safe_url_owner")
    unsafe_job = AnalysisJob.objects.create(
        user=owner,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="javascript:alert(1)",
        source_id="dQw4w9WgXcQ",
        source_title="Unsafe URL Job",
        quota_source=AnalysisJob.QuotaSource.FREE,
        max_comments=500,
    )
    safe_job = AnalysisJob.objects.create(
        user=owner,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Safe URL Job",
        quota_source=AnalysisJob.QuotaSource.FREE,
        max_comments=500,
    )

    client.force_login(owner)
    unsafe_resp = client.get(f"/jobs/{unsafe_job.id}/")
    assert unsafe_resp.status_code == 200
    assert unsafe_resp.context["safe_source_url"] == ""
    assert 'href="javascript:' not in unsafe_resp.content.decode("utf-8").lower()

    safe_resp = client.get(f"/jobs/{safe_job.id}/")
    assert safe_resp.status_code == 200
    assert safe_resp.context["safe_source_url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert 'href="https://www.youtube.com/watch?v=dQw4w9WgXcQ"' in safe_resp.content.decode("utf-8")


@pytest.mark.django_db
def test_create_job_duplicate_active_job_guard_prevents_double_charge(client, monkeypatch):
    cache.clear()
    from dashboard import views as dashboard_views

    user = _make_user("dup_guard", free_trial_used=True, credit_balance=2)
    client.force_login(user)

    monkeypatch.setattr(
        dashboard_views,
        "probe_target_availability",
        lambda url, sort_order="NEWEST": TargetProbeResult(
            valid=True,
            platform="YOUTUBE",
            source_id="dQw4w9WgXcQ",
            title="Video Duplikat",
            error_message=None,
        ),
    )
    dispatched = []
    monkeypatch.setattr(dashboard_views.run_analysis_job, "delay", lambda jid: dispatched.append(jid))

    resp1 = client.post(
        "/jobs/create/",
        {"source_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "sort_order": "NEWEST"},
    )
    resp2 = client.post(
        "/jobs/create/",
        {"source_url": "https://youtu.be/dQw4w9WgXcQ", "sort_order": "NEWEST"},
    )
    assert resp1.status_code == 302
    assert resp2.status_code == 302
    assert resp1["Location"] == resp2["Location"]

    assert AnalysisJob.objects.filter(user=user).count() == 1
    assert len(dispatched) == 1
    user.refresh_from_db()
    assert user.credit_balance == 1


@pytest.mark.django_db
def test_create_job_validation_failure_preserves_draft_url_and_sort_order(client):
    cache.clear()
    user = _make_user("draft_user")
    client.force_login(user)

    bad_url = "https://tiktok.com/@sample/video/12345"
    resp = client.post(
        "/jobs/create/",
        {"source_url": bad_url, "sort_order": "RELEVANT"},
    )
    assert resp.status_code == 302
    assert resp["Location"] == "/"

    home_resp = client.get("/")
    assert home_resp.status_code == 200
    html = home_resp.content.decode("utf-8")
    assert bad_url in html
    assert 'value="RELEVANT" selected' in html

    # Subsequent fresh GET clears the one-shot draft
    home_again = client.get("/")
    assert bad_url not in home_again.content.decode("utf-8")


@pytest.mark.django_db
def test_download_asset_supports_inline_for_png_only_and_sets_no_store_headers(client, tmp_path):
    owner = _make_user("inline_owner")
    job = AnalysisJob.objects.create(
        user=owner,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Inline Test",
        quota_source=AnalysisJob.QuotaSource.FREE,
        max_comments=500,
        status=AnalysisJob.Status.COMPLETED,
        progress_percent=100,
    )
    job_dir = tmp_path / str(job.id)
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "raw.csv").write_bytes(b"\xef\xbb\xbfcomment_id,text\n1,ok\n")
    (job_dir / "chart_distribution.png").write_bytes(b"\x89PNG\r\n\x1a\npng")
    job.raw_csv_path = f"{job.id}/raw.csv"
    job.chart_dist_png_path = f"{job.id}/chart_distribution.png"
    job.save(update_fields=["raw_csv_path", "chart_dist_png_path"])

    client.force_login(owner)
    with override_settings(PRIVATE_STORAGE_ROOT=tmp_path):
        png_inline = client.get(f"/jobs/{job.id}/download/chart_dist_png/?inline=1")
        assert png_inline.status_code == 200
        assert png_inline["Content-Disposition"].startswith("inline;")
        assert png_inline["Cache-Control"] == "private, no-store"
        png_inline.close()

        csv_inline = client.get(f"/jobs/{job.id}/download/raw_csv/?inline=1")
        assert csv_inline.status_code == 200
        assert csv_inline["Content-Disposition"].startswith("attachment;")
        assert csv_inline["Cache-Control"] == "private, no-store"
        csv_inline.close()


@pytest.mark.django_db
def test_htmx_unauthenticated_request_returns_204_with_hx_redirect(client):
    resp = client.get("/history/", HTTP_HX_REQUEST="true")
    assert resp.status_code == 204
    assert resp["HX-Redirect"].startswith("/accounts/login/")


@pytest.mark.django_db
def test_favicon_login_legal_links_and_history_auto_refresh(client):
    fav = client.get("/favicon.ico")
    assert fav.status_code == 200
    assert "image/svg+xml" in fav["Content-Type"]

    login_resp = client.get("/accounts/login/")
    assert login_resp.status_code == 200
    login_html = login_resp.content.decode("utf-8")
    assert 'href="/terms/"' in login_html
    assert 'href="/privacy/"' in login_html

    owner = _make_user("hist_refresh")
    job = AnalysisJob.objects.create(
        user=owner,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Active Job",
        quota_source=AnalysisJob.QuotaSource.FREE,
        max_comments=500,
        status=AnalysisJob.Status.LABELING,
        progress_percent=70,
    )
    client.force_login(owner)
    hist_active = client.get("/history/").content.decode("utf-8")
    assert "every 5s" in hist_active

    job.status = AnalysisJob.Status.COMPLETED
    job.progress_percent = 100
    job.save(update_fields=["status", "progress_percent"])
    hist_done = client.get("/history/").content.decode("utf-8")
    assert "every 5s" not in hist_done


@pytest.mark.django_db
def test_admin_and_superadmin_get_unlimited_quota_in_ui_and_job_creation(client, monkeypatch):
    cache.clear()
    from dashboard import views as dashboard_views

    admin = _make_user("super_ui", is_staff=True, is_superuser=True, free_trial_used=True, credit_balance=0)
    client.force_login(admin)

    home_html = client.get("/").content.decode("utf-8")
    assert "Admin Unlimited" in home_html
    assert "Kuota Analisis Anda Saat Ini Habis" not in home_html

    monkeypatch.setattr(
        dashboard_views,
        "probe_target_availability",
        lambda url, sort_order="NEWEST": TargetProbeResult(
            valid=True,
            platform="YOUTUBE",
            source_id="dQw4w9WgXcQ",
            title="Video Admin",
            error_message=None,
        ),
    )
    dispatched = []
    monkeypatch.setattr(dashboard_views.run_analysis_job, "delay", lambda jid: dispatched.append(jid))

    resp = client.post(
        "/jobs/create/",
        {"source_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "sort_order": "NEWEST"},
    )
    assert resp.status_code == 302
    job = AnalysisJob.objects.get(user=admin)
    assert job.quota_source == AnalysisJob.QuotaSource.ADMIN
    assert job.max_comments == 5000
    assert dispatched == [str(job.id)]

    admin.refresh_from_db()
    assert admin.credit_balance == 0


@pytest.mark.django_db
def test_public_demo_page_and_thesis_drafts_without_login(client):
    from analyzer.thesis import build_thesis_drafts

    # Landing page links to /demo/ and reflects updated 9K / 25K / 75K prices
    landing_html = client.get("/").content.decode("utf-8")
    assert 'href="/demo/"' in landing_html
    assert "9.000" in landing_html
    assert "25.000" in landing_html
    assert "75.000" in landing_html
    assert "doku" not in landing_html.lower()
    assert "harga" not in landing_html.lower()

    # /demo/ is accessible without login and renders full preview + Bab III & IV tabs
    demo_resp = client.get("/demo/")
    assert demo_resp.status_code == 200
    demo_html = demo_resp.content.decode("utf-8")
    assert "Mode Pratinjau Publik" in demo_html
    assert "Draf Bab III (Metodologi)" in demo_html
    assert "Draf Bab IV (Hasil &amp; Pembahasan)" in demo_html
    assert "Wilie" in demo_html
    assert "Adriani" in demo_html
    assert "Liu, B. (2012)" in demo_html
    assert "Wongso, W. (2020)" in demo_html
    assert "hasil_analisis.csv" in demo_html
    assert "Kata Kunci Komentar Positif" in demo_html
    assert "Kata Kunci Komentar Negatif" in demo_html
    assert "Frasa Komentar Positif" in demo_html
    assert "Frasa Komentar Negatif" in demo_html
    assert "dashboard/demo/chart_distribution.png" in demo_html
    assert "dashboard/demo/wordcloud_positive.png" in demo_html
    assert "dashboard/demo/wordcloud_negative.png" in demo_html
    assert "doku" not in demo_html.lower()

    # Login page also links to /demo/
    login_html = client.get("/accounts/login/").content.decode("utf-8")
    assert 'href="/demo/"' in login_html

    # Direct unit test of thesis draft generator for YouTube + zero-clean edge case
    yt_drafts = build_thesis_drafts(
        platform="YOUTUBE",
        source_title="Debat Kebijakan Publik 2026",
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        sort_order="NEWEST",
        raw_count=1000,
        duplicate_removed_count=20,
        empty_removed_count=30,
        clean_count=950,
        counts={"Positif": 200, "Netral": 150, "Negatif": 600},
        percentages={"Positif": 21.05, "Netral": 15.79, "Negatif": 63.16},
        avg_confidence=0.895,
        high_confidence_ratio=84.2,
        top_keywords=[("kebijakan", 180), ("masyarakat", 120)],
        representative_comments=[
            {"sentiment": "Negatif", "text": "Kebijakan ini memberatkan masyarakat kecil.", "confidence_score": 0.96}
        ],
    )
    assert "BAB III" in yt_drafts["bab3"]
    assert "YouTube Data API v3" in yt_drafts["bab3"]
    assert "BAB IV" in yt_drafts["bab4"]
    assert "600 komentar (63,16%)" in yt_drafts["bab4"]
    assert "Kebijakan ini memberatkan masyarakat kecil." in yt_drafts["bab4"]
    assert "DAFTAR PUSTAKA (Format APA Edisi ke-7)" in yt_drafts["bab3"]
    assert "DAFTAR PUSTAKA (Format APA Edisi ke-7)" in yt_drafts["bab4"]

    zero_drafts = build_thesis_drafts(
        platform="PLAYSTORE",
        source_title="Aplikasi Kosong",
        source_url="",
        sort_order="RELEVANT",
        raw_count=15,
        duplicate_removed_count=5,
        empty_removed_count=10,
        clean_count=0,
        counts=None,
        percentages=None,
        avg_confidence=None,
        high_confidence_ratio=None,
        top_keywords=[],
        representative_comments=[],
    )
    assert "0 komentar bersih" in zero_drafts["bab4"]
    assert "\u2014" not in yt_drafts["bab3"]
    assert "\u2014" not in yt_drafts["bab4"]
    assert "\u2014" not in landing_html
    assert "\u2014" not in demo_html
    assert "\u2014" not in login_html
    assert "cdn.tailwindcss.com" not in landing_html
    assert "cdn.jsdelivr.net" not in demo_html
    assert "unpkg.com" not in landing_html



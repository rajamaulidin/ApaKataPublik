import re
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import googleapiclient.discovery
import pandas as pd
import pytest
import responses
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone

from accounts.adapters import GoogleSocialAccountAdapter
from accounts.models import DeletedTrialHash, normalize_email_for_trial_hash
from analyzer.assets import generate_job_assets
from analyzer.models import AnalysisJob
from analyzer.nlp import (
    CLEAN_COLUMNS,
    MODEL_BENCHMARK_METADATA,
    RAW_COLUMNS,
    PreprocessingOutput,
    preprocess_comments,
)
from analyzer.validators import probe_target_availability
from billing.analytics import build_conversion_analytics
from billing.doku import generate_doku_get_signature
from billing.models import PaymentOrder
from billing.tasks import expire_pending_orders


@pytest.mark.django_db
@override_settings(
    SUPPORT_EMAIL="support@apakatapublik.id",
    SUPPORT_WHATSAPP="+62 831-2192-4078",
)
def test_support_contacts_and_refund_policy_rendered_in_legal_and_footer(client):
    for path in ("/", "/terms/", "/privacy/", "/demo/"):
        resp = client.get(path)
        assert resp.status_code == 200
        html = resp.content.decode("utf-8")
        assert "mailto:support@apakatapublik.id" in html
        assert "https://wa.me/6283121924078" in html

    terms_html = client.get("/terms/").content.decode("utf-8")
    assert "3x24 jam" in terms_html
    assert "Turnitin" in terms_html

    privacy_html = client.get("/privacy/").content.decode("utf-8")
    assert "UU PDP" in privacy_html
    assert "User_001" in privacy_html
    assert "Hapus Akun" in privacy_html


@pytest.mark.django_db
@override_settings(
    DOKU_CLIENT_ID="MCH-CHECK-01",
    DOKU_SECRET_KEY="SK-CHECK-SECRET",
    DOKU_BASE_URL="https://api-sandbox.doku.com",
)
@responses.activate
def test_pending_order_reuse_resume_and_doku_check_status_reconciliation(client):
    user = get_user_model().objects.create_user(username="reconcile_u", email="rec@example.com")
    other = get_user_model().objects.create_user(username="other_u", email="other@example.com")
    client.force_login(user)

    existing = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-PEND-REUSE-1",
        package_code="CREDIT_1",
        amount_idr=9000,
        status=PaymentOrder.Status.PENDING,
        payment_url="https://checkout.doku.com/c/reuse-session",
    )

    # Submitting checkout again within 25 minutes reuses existing PENDING order (zero extra API call)
    resp = client.post("/billing/checkout/CREDIT_1/")
    assert resp.status_code == 302
    assert resp.headers["Location"] == "https://checkout.doku.com/c/reuse-session"
    assert PaymentOrder.objects.filter(user=user).count() == 1

    # Owner can resume via internal redirect without leaking doku.com URL into /langganan/ HTML
    resume_resp = client.get(f"/billing/orders/{existing.invoice_number}/resume/")
    assert resume_resp.status_code == 302
    assert resume_resp.headers["Location"] == "https://checkout.doku.com/c/reuse-session"

    # IDOR check: another user cannot resume or check status of someone else's order
    client.force_login(other)
    assert client.get(f"/billing/orders/{existing.invoice_number}/resume/").status_code == 404
    assert client.post(f"/billing/orders/{existing.invoice_number}/check-status/").status_code == 404

    # Owner triggers Check Status -> GET /orders/v1/status/{invoice} without Digest header
    client.force_login(user)
    captured_headers = {}

    def _status_callback(request):
        captured_headers.update(dict(request.headers))
        expected_sig = generate_doku_get_signature(
            client_id=request.headers["Client-Id"],
            request_id=request.headers["Request-Id"],
            request_timestamp=request.headers["Request-Timestamp"],
            request_target=f"/orders/v1/status/{existing.invoice_number}",
            secret_key="SK-CHECK-SECRET",
        )
        assert request.headers["Signature"] == expected_sig
        assert "Digest" not in request.headers
        return (
            200,
            {"Content-Type": "application/json"},
            '{"order":{"invoice_number":"AKP-PEND-REUSE-1","amount":9000},"transaction":{"status":"SUCCESS"}}',
        )

    responses.add_callback(
        responses.GET,
        f"https://api-sandbox.doku.com/orders/v1/status/{existing.invoice_number}",
        callback=_status_callback,
    )

    check_resp = client.post(f"/billing/orders/{existing.invoice_number}/check-status/", follow=True)
    assert check_resp.status_code == 200
    existing.refresh_from_db()
    user.refresh_from_db()
    assert existing.status == PaymentOrder.Status.PAID
    assert user.credit_balance == 1


@pytest.mark.django_db
@override_settings(
    DOKU_CLIENT_ID="MCH-TASK-01",
    DOKU_SECRET_KEY="SK-TASK-SECRET",
    DOKU_BASE_URL="https://api-sandbox.doku.com",
)
@responses.activate
def test_expire_pending_orders_reconciles_paid_order_before_expiring():
    user = get_user_model().objects.create_user(username="late_pay", email="late@example.com")
    paid_order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-LATE-PAID",
        package_code="RISET_5",
        amount_idr=25000,
        status=PaymentOrder.Status.PENDING,
    )
    abandoned_order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-LATE-DEAD",
        package_code="CREDIT_1",
        amount_idr=9000,
        status=PaymentOrder.Status.PENDING,
    )
    old_ts = timezone.now() - timedelta(minutes=60)
    PaymentOrder.objects.filter(id__in=[paid_order.id, abandoned_order.id]).update(created_at=old_ts)

    responses.add(
        responses.GET,
        "https://api-sandbox.doku.com/orders/v1/status/AKP-LATE-PAID",
        json={"order": {"invoice_number": "AKP-LATE-PAID", "amount": 25000}, "transaction": {"status": "SUCCESS"}},
        status=200,
    )
    responses.add(
        responses.GET,
        "https://api-sandbox.doku.com/orders/v1/status/AKP-LATE-DEAD",
        json={"order": {"invoice_number": "AKP-LATE-DEAD", "amount": 9000}, "transaction": {"status": "PENDING"}},
        status=200,
    )

    expired_count = expire_pending_orders()
    assert expired_count == 1
    paid_order.refresh_from_db()
    abandoned_order.refresh_from_db()
    user.refresh_from_db()
    assert paid_order.status == PaymentOrder.Status.PAID
    assert abandoned_order.status == PaymentOrder.Status.EXPIRED
    assert user.credit_balance == 5


def test_probe_target_availability_caches_valid_result_and_skips_transient_errors(monkeypatch):
    call_count = {"n": 0}

    def fake_build(*args, **kwargs):
        call_count["n"] += 1
        client = MagicMock()
        client.videos.return_value.list.return_value.execute.return_value = {
            "items": [{"snippet": {"title": "Video Cache Test"}}]
        }
        client.commentThreads.return_value.list.return_value.execute.return_value = {
            "items": [{"id": "c1"}]
        }
        return client

    monkeypatch.setattr(googleapiclient.discovery, "build", fake_build)
    r1 = probe_target_availability("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    r2 = probe_target_availability("https://youtu.be/dQw4w9WgXcQ")
    assert r1.valid is True
    assert r2.valid is True
    assert r2.title == "Video Cache Test"
    assert call_count["n"] == 1

    # Transient network failure must NOT be cached
    cache.clear()
    err_calls = {"n": 0}

    def failing_build(*args, **kwargs):
        err_calls["n"] += 1
        raise RuntimeError("temporary timeout")

    monkeypatch.setattr(googleapiclient.discovery, "build", failing_build)
    e1 = probe_target_availability("https://www.youtube.com/watch?v=AbCdEfGhIjK")
    e2 = probe_target_availability("https://www.youtube.com/watch?v=AbCdEfGhIjK")
    assert e1.valid is False
    assert e2.valid is False
    assert err_calls["n"] == 2


@pytest.mark.django_db
def test_admin_login_post_rate_limited_after_five_attempts(client):
    for attempt in range(5):
        resp = client.post(
            "/admin/login/",
            {"username": "nobody", "password": f"wrong-{attempt}"},
        )
        assert resp.status_code in (200, 302)

    blocked = client.post(
        "/admin/login/",
        {"username": "nobody", "password": "wrong-6"},
    )
    assert blocked.status_code == 429


def test_strict_csp_has_no_unsafe_inline_scripts_and_templates_have_no_inline_js():
    root = Path(__file__).resolve().parent.parent
    caddy = (root / "Caddyfile").read_text(encoding="utf-8")
    assert "script-src 'self';" in caddy
    assert "script-src 'self' 'unsafe-inline'" not in caddy

    inline_script_re = re.compile(r"<script(?![^>]*\bsrc=)(?![^>]*type=[\"']application/json[\"'])[^>]*>", re.I)
    for html_file in (root / "templates").rglob("*.html"):
        text = html_file.read_text(encoding="utf-8")
        assert not inline_script_re.search(text), f"Inline script found in {html_file}"


@pytest.mark.django_db
def test_seo_endpoints_meta_tags_and_custom_error_templates(client):
    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    robots_text = robots.content.decode("utf-8")
    assert "Disallow: /jobs/" in robots_text
    assert "Disallow: /admin/" in robots_text
    assert "Sitemap:" in robots_text

    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    sitemap_xml = sitemap.content.decode("utf-8")
    assert "/demo/" in sitemap_xml
    assert "/terms/" in sitemap_xml
    assert "/privacy/" in sitemap_xml

    landing_html = client.get("/").content.decode("utf-8")
    assert 'name="description"' in landing_html
    assert 'property="og:title"' in landing_html
    assert 'property="og:image"' in landing_html

    root = Path(__file__).resolve().parent.parent
    assert (root / "templates" / "404.html").is_file()
    assert (root / "templates" / "500.html").is_file()


@pytest.mark.django_db
def test_healthcheck_returns_503_when_cache_fails_without_leaking_error(client, monkeypatch):
    def broken_set(*args, **kwargs):
        raise RuntimeError("secret-redis-password-leak")

    monkeypatch.setattr("config.urls.cache.set", broken_set)
    resp = client.get("/health/")
    assert resp.status_code == 503
    payload = resp.json()
    assert payload["status"] == "degraded"
    assert payload["checks"]["cache"] == "error"
    assert "secret-redis-password-leak" not in resp.content.decode("utf-8")


@pytest.mark.django_db
def test_self_service_account_deletion_erases_files_preserves_orders_and_blocks_trial_reset(
    client, tmp_path, settings
):
    settings.PRIVATE_STORAGE_ROOT = tmp_path
    user = get_user_model().objects.create_user(
        username="u_del",
        email="R.Aja.Student+test@gmail.com",
        google_id="google-uid-999",
        free_trial_used=True,
        credit_balance=2,
    )
    job = AnalysisJob.objects.create(
        user=user,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Video Uji Hapus",
        quota_source=AnalysisJob.QuotaSource.FREE,
        max_comments=500,
        status=AnalysisJob.Status.COMPLETED,
    )
    job_dir = tmp_path / str(job.id)
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "raw.csv").write_text("dummy", encoding="utf-8")

    order = PaymentOrder.objects.create(
        user=user,
        invoice_number="AKP-KEEP-LEDGER-1",
        package_code="CREDIT_1",
        amount_idr=9000,
        status=PaymentOrder.Status.PAID,
        paid_at=timezone.now(),
    )

    client.force_login(user)

    # Wrong confirmation word must NOT delete account
    bad_resp = client.post("/account/delete/", {"confirm_text": "SALAH"}, follow=True)
    assert bad_resp.status_code == 200
    assert get_user_model().objects.filter(pk=user.pk).exists()

    # Exact "HAPUS" confirmation deletes user, jobs, and files
    ok_resp = client.post("/account/delete/", {"confirm_text": "HAPUS"})
    assert ok_resp.status_code == 302
    assert not get_user_model().objects.filter(pk=user.pk).exists()
    assert not AnalysisJob.objects.filter(id=job.id).exists()
    assert not job_dir.exists()

    # PaymentOrder preserved anonymously for accounting and analytics does not crash
    order.refresh_from_db()
    assert order.user is None
    metrics = build_conversion_analytics()
    assert metrics["gross_revenue_idr"] == 9000

    # One-way hash recorded (no raw email stored)
    assert DeletedTrialHash.objects.count() == 2
    assert normalize_email_for_trial_hash("r.aja.student+new@gmail.com") == "rajastudent@gmail.com"

    # Re-signup via Google OAuth with Gmail dot/plus alias still marks free_trial_used=True
    adapter = GoogleSocialAccountAdapter()
    new_user = get_user_model()(username="rejoined", email="rajastudent+second@gmail.com")
    sociallogin = SimpleNamespace(
        user=new_user,
        account=SimpleNamespace(provider="google", uid="different-uid-777"),
    )
    # Bypass DefaultSocialAccountAdapter.save_user full allauth form flow by checking adapter logic
    from accounts.models import has_prior_deleted_trial

    assert has_prior_deleted_trial(email="rajastudent+second@gmail.com", google_id="different-uid-777") is True
    assert has_prior_deleted_trial(email="brandnew@gmail.com", google_id="google-uid-999") is True
    assert has_prior_deleted_trial(email="brandnew@gmail.com", google_id="brandnew-uid") is False
    assert adapter.is_open_for_signup(None, sociallogin) is True


@pytest.mark.django_db
def test_staff_cannot_self_delete_via_web_form(client):
    staff = get_user_model().objects.create_user(
        username="admin_keep", email="admin@example.com", is_staff=True, is_superuser=True
    )
    client.force_login(staff)
    resp = client.post("/account/delete/", {"confirm_text": "HAPUS"}, follow=True)
    assert resp.status_code == 200
    assert get_user_model().objects.filter(pk=staff.pk).exists()


def test_csv_author_anonymization_consistent_and_handles_blank_authors(tmp_path):
    raw_df = pd.DataFrame(
        [
            {"comment_id": "1", "author": "Budi Real Name", "text": "Bagus sekali aplikasinya!", "like_count": 1, "published_at": "2026-03-01", "rating": 5},
            {"comment_id": "2", "author": "Budi Real Name", "text": "Mantap banget pelayanannya!", "like_count": 2, "published_at": "2026-03-02", "rating": 5},
            {"comment_id": "3", "author": "", "text": "Biasa saja sih menurut saya.", "like_count": 0, "published_at": "2026-03-03", "rating": 3},
        ],
        columns=RAW_COLUMNS,
    )
    clean_df = pd.DataFrame(
        [{"comment_id": "1", "text_raw": "Bagus sekali aplikasinya!", "text_normalized": "bagus sekali aplikasinya", "tokens_clean": "bagus aplikasi"}],
        columns=CLEAN_COLUMNS,
    )
    labeled_df = clean_df.copy()
    labeled_df["sentiment"] = ["Positif"]
    labeled_df["confidence_score"] = [0.95]
    prep = PreprocessingOutput(
        raw_df=raw_df,
        clean_df=clean_df,
        raw_count=3,
        duplicate_removed_count=0,
        empty_removed_count=2,
        clean_count=1,
        wordcloud_tokens=["bagus", "aplikasi"],
    )
    assets = generate_job_assets(
        job_uuid="anon-test-001",
        platform="YOUTUBE",
        source_title="Uji Anonim",
        prep=prep,
        labeled_df=labeled_df,
        summary={"counts": {"Positif": 1, "Netral": 0, "Negatif": 0}, "percentages": {"Positif": 100.0, "Netral": 0.0, "Negatif": 0.0}, "benchmark": dict(MODEL_BENCHMARK_METADATA), "top_keywords": [("bagus", 1)]},
        avg_confidence=0.95,
        storage_root=tmp_path,
    )
    loaded = pd.read_csv(tmp_path / assets.full_csv_path, encoding="utf-8-sig")
    assert loaded.loc[0, "author"] == "User_001"
    assert loaded.loc[1, "author"] == "User_001"
    assert loaded.loc[2, "author"] == "Anonim"
    assert "Budi Real Name" not in (tmp_path / assets.full_csv_path).read_text(encoding="utf-8-sig")


def test_non_standard_indonesian_slang_sarcasm_and_emoji_only_preprocessing():
    records = [
        {"comment_id": "1", "author": "a", "text": "😂😂😂🔥🔥🔥", "like_count": 0, "published_at": "", "rating": 5},
        {"comment_id": "2", "author": "b", "text": "bgs bgt tp lemot parah sih gak ngotak", "like_count": 0, "published_at": "", "rating": 1},
        {"comment_id": "3", "author": "c", "text": "Hebat banget aplikasinya, tiap mau bayar langsung force close!", "like_count": 0, "published_at": "", "rating": 1},
    ]
    prep = preprocess_comments(records)
    # Emoji-only comment is removed cleanly as noise; slang & sarcasm comments survive normalization
    assert prep.raw_count == 3
    assert prep.empty_removed_count == 1
    assert prep.clean_count == 2
    norm_texts = list(prep.clean_df["text_normalized"])
    assert any("tidak" in t or "bagus" in t for t in norm_texts)
    assert any("force close" in t for t in norm_texts)


@pytest.mark.django_db
def test_idor_blocked_across_job_detail_status_and_download(client, tmp_path, settings):
    settings.PRIVATE_STORAGE_ROOT = tmp_path
    owner = get_user_model().objects.create_user(username="owner_x", email="owner_x@example.com")
    attacker = get_user_model().objects.create_user(username="attacker_x", email="attacker_x@example.com")
    job = AnalysisJob.objects.create(
        user=owner,
        platform=AnalysisJob.Platform.YOUTUBE,
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        source_id="dQw4w9WgXcQ",
        source_title="Private Job",
        quota_source=AnalysisJob.QuotaSource.FREE,
        max_comments=500,
        status=AnalysisJob.Status.COMPLETED,
    )
    job_dir = tmp_path / str(job.id)
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "raw.csv").write_text("col\nval\n", encoding="utf-8")
    job.raw_csv_path = f"{job.id}/raw.csv"
    job.save(update_fields=["raw_csv_path"])

    client.force_login(attacker)
    assert client.get(f"/jobs/{job.id}/").status_code == 404
    assert client.get(f"/jobs/{job.id}/status/").status_code == 404
    assert client.get(f"/jobs/{job.id}/download/raw_csv/").status_code == 404

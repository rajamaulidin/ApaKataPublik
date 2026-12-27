import shutil
import uuid
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, logout
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from django_ratelimit.decorators import ratelimit

from accounts.models import record_deleted_trial_user

from analyzer.formatting import fmt_id_dec as _format_id_decimal, fmt_id_int as _format_id_int
from analyzer.models import AnalysisJob
from analyzer.nlp import MODEL_BENCHMARK_METADATA, SENTIMENT_LABELS
from analyzer.tasks import fail_and_refund_job, run_analysis_job
from analyzer.thesis import build_thesis_drafts
from analyzer.validators import parse_target_url, probe_target_availability
from billing.constants import PACKAGES, STOREFRONT_PACKAGE_CODES
from billing.quota import QuotaError, get_available_quota_options, reserve_quota_for_job
from billing.views import _PACKAGE_DISPLAY_META, _format_idr
from dashboard.demo_data import build_demo_context

ACTIVE_JOB_STATUSES = frozenset(
    {
        AnalysisJob.Status.QUEUED,
        AnalysisJob.Status.CRAWLING,
        AnalysisJob.Status.PREPROCESSING,
        AnalysisJob.Status.LABELING,
        AnalysisJob.Status.GENERATING_ASSETS,
    }
)

STAGE_LABELS = {
    AnalysisJob.Status.QUEUED: "Menunggu Antrean",
    AnalysisJob.Status.CRAWLING: "Mengambil Komentar",
    AnalysisJob.Status.PREPROCESSING: "Membersihkan Teks",
    AnalysisJob.Status.LABELING: "Pelabelan Sentimen",
    AnalysisJob.Status.GENERATING_ASSETS: "Menyusun Grafik & CSV",
    AnalysisJob.Status.COMPLETED: "Selesai",
    AnalysisJob.Status.FAILED: "Gagal",
}

PLATFORM_LABELS = {
    AnalysisJob.Platform.YOUTUBE: "YouTube",
    AnalysisJob.Platform.PLAYSTORE: "Google Play Store",
}

QUOTA_SOURCE_LABELS = {
    AnalysisJob.QuotaSource.FREE: "1x Percobaan Gratis",
    AnalysisJob.QuotaSource.CREDIT: "Saldo Kredit",
    AnalysisJob.QuotaSource.SUBSCRIPTION: "Langganan Aktif",
    AnalysisJob.QuotaSource.ADMIN: "Admin Unlimited",
}

ASSET_FIELD_MAP = {
    "full_csv": ("labeled_csv_path", "text/csv; charset=utf-8"),
    "raw_csv": ("raw_csv_path", "text/csv; charset=utf-8"),
    "clean_csv": ("clean_csv_path", "text/csv; charset=utf-8"),
    "labeled_csv": ("labeled_csv_path", "text/csv; charset=utf-8"),
    "chart_dist_png": ("chart_dist_png_path", "image/png"),
    "wordcloud_png": ("wordcloud_png_path", "image/png"),
    "wordcloud_pos_png": ("wordcloud_pos_png_path", "image/png"),
    "wordcloud_neg_png": ("wordcloud_neg_png_path", "image/png"),
}


def _build_job_status_context(job: AnalysisJob) -> dict:
    return {
        "job": job,
        "is_active": job.status in ACTIVE_JOB_STATUSES,
        "stage_label": STAGE_LABELS.get(job.status, job.status),
        "platform_label": PLATFORM_LABELS.get(job.platform, job.platform),
    }


def _resolve_asset_file(job: AnalysisJob, asset_type: str) -> tuple[Path, str]:
    asset_spec = ASSET_FIELD_MAP.get(asset_type)
    if asset_spec is None:
        raise Http404("Jenis berkas tidak ditemukan.")

    field_name, content_type = asset_spec
    rel_path = getattr(job, field_name, None)
    if not rel_path:
        raise Http404("Berkas tidak tersedia.")

    storage_root = Path(settings.PRIVATE_STORAGE_ROOT).resolve()
    candidate = (storage_root / rel_path).resolve()
    if not candidate.is_relative_to(storage_root) or not candidate.is_file():
        raise Http404("Berkas tidak ditemukan.")

    return candidate, content_type


def _safe_http_url(url: str | None) -> str:
    """Return url only if it uses an explicit http:// or https:// scheme."""
    cleaned = (url or "").strip()
    if cleaned.lower().startswith(("https://", "http://")):
        return cleaned
    return ""


def _dominant_sentiment(summary: dict | None) -> str | None:
    if not isinstance(summary, dict):
        return None
    counts = summary.get("counts")
    if not isinstance(counts, dict) or not counts:
        return None
    best_label = max(SENTIMENT_LABELS, key=lambda lbl: int(counts.get(lbl, 0)))
    if int(counts.get(best_label, 0)) <= 0:
        return None
    return best_label


def ratelimited_view(request, exception=None):
    """Return a clean HTTP 429 notice when rate limits on validation or job creation are hit."""
    message = (
        "Terlalu banyak permintaan dalam 1 menit. Silakan tunggu sebentar lalu coba kembali. "
        "Kuota analisis Anda tidak terpotong."
    )
    if request.headers.get("HX-Request") == "true":
        return render(
            request,
            "dashboard/partials/validation_result.html",
            {"rate_limit_error": message},
            status=429,
        )

    quota = get_available_quota_options(request.user) if request.user.is_authenticated else None
    return render(
        request,
        "dashboard/rate_limited.html",
        {"error_message": message, "quota": quota},
        status=429,
    )


@require_GET
def home(request):
    """Render public landing page for guests or the analysis studio for logged-in users."""
    if not request.user.is_authenticated:
        landing_packages = []
        for code in STOREFRONT_PACKAGE_CODES:
            pkg = PACKAGES[code]
            meta = _PACKAGE_DISPLAY_META[code]
            landing_packages.append(
                {
                    **pkg,
                    **meta,
                    "price_display": _format_idr(pkg["amount_idr"]),
                }
            )
        demo = build_demo_context()
        return render(
            request,
            "dashboard/landing.html",
            {
                "packages": landing_packages,
                "demo_preview": demo,
            },
        )

    quota = get_available_quota_options(request.user)
    draft_source_url = request.session.pop("draft_source_url", "")
    draft_sort_order = request.session.pop("draft_sort_order", "NEWEST")
    return render(
        request,
        "dashboard/home.html",
        {
            "quota": quota,
            "active_nav": "home",
            "draft_source_url": draft_source_url,
            "draft_sort_order": draft_sort_order,
        },
    )


@login_required
@require_POST
@ratelimit(key="ip", rate="30/m", block=True)
@ratelimit(key="user", rate="15/m", block=True)
def validate_url(request):
    """Pre-check target URL and comment availability via HTMX without deducting quota."""
    source_url = (request.POST.get("source_url") or request.POST.get("url") or "").strip()
    sort_order = (request.POST.get("sort_order") or "NEWEST").strip().upper()
    result = probe_target_availability(source_url, sort_order=sort_order)
    return render(
        request,
        "dashboard/partials/validation_result.html",
        {
            "result": result,
            "source_url": source_url,
            "sort_order": sort_order,
            "platform_label": PLATFORM_LABELS.get(result.platform or "", result.platform or ""),
        },
    )


@login_required
@require_POST
@ratelimit(key="ip", rate="20/m", block=True)
@ratelimit(key="user", rate="10/m", block=True)
def create_job(request):
    """Re-validate target URL, atomically reserve quota, create job, and enqueue Celery task."""
    source_url = (request.POST.get("source_url") or request.POST.get("url") or "").strip()
    sort_order = (request.POST.get("sort_order") or "NEWEST").strip().upper()
    preferred_source = (request.POST.get("preferred_source") or "").strip().upper() or None

    probe = probe_target_availability(source_url, sort_order=sort_order)
    if not probe.valid:
        request.session["draft_source_url"] = source_url[:500]
        request.session["draft_sort_order"] = sort_order if sort_order in ("NEWEST", "RELEVANT") else "NEWEST"
        messages.error(
            request,
            probe.error_message
            or "Link tidak valid atau komentar tidak tersedia. Kuota Anda tidak terpotong.",
        )
        return redirect("dashboard:home")

    normalized_url = probe.normalized_url
    if not normalized_url:
        try:
            normalized_url = parse_target_url(source_url).normalized_url
        except ValueError as exc:
            request.session["draft_source_url"] = source_url[:500]
            request.session["draft_sort_order"] = sort_order if sort_order in ("NEWEST", "RELEVANT") else "NEWEST"
            messages.error(request, str(exc))
            return redirect("dashboard:home")

    job_id = uuid.uuid4()
    try:
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            existing_active = (
                AnalysisJob.objects.filter(
                    user=request.user,
                    platform=probe.platform,
                    source_id=probe.source_id,
                    status__in=ACTIVE_JOB_STATUSES,
                )
                .order_by("-created_at")
                .first()
            )
            if existing_active is not None:
                messages.info(
                    request,
                    "Analisis untuk tautan ini sedang berjalan. Anda diarahkan ke halaman progres tanpa memotong kuota tambahan.",
                )
                return redirect("dashboard:job_detail", job_id=existing_active.id)

            quota_source, max_comments = reserve_quota_for_job(
                user_id=request.user.pk,
                preferred_source=preferred_source,
                job_id=job_id,
            )
            job = AnalysisJob.objects.create(
                id=job_id,
                user=request.user,
                platform=probe.platform,
                source_url=normalized_url,
                source_id=probe.source_id,
                source_title=(probe.title or "")[:500],
                sort_order=sort_order,
                quota_source=quota_source,
                max_comments=max_comments,
            )
    except QuotaError as exc:
        messages.warning(request, str(exc))
        return redirect("billing:pricing")

    try:
        run_analysis_job.delay(str(job.id))
    except Exception as exc:
        refunded = fail_and_refund_job(job, exc, context_label="Enqueue analysis job")
        if refunded:
            messages.error(
                request,
                "Gagal mengirim tugas ke antrean pemrosesan. Kuota/kredit Anda telah dikembalikan otomatis.",
            )
        else:
            messages.error(
                request,
                "Gagal mengirim tugas ke antrean pemrosesan. Silakan hubungi dukungan jika kuota belum kembali.",
            )
        return redirect("dashboard:job_detail", job_id=job.id)

    return redirect("dashboard:job_detail", job_id=job.id)


@login_required
@require_GET
def job_detail(request, job_id):
    """Render owner-only job progress, interactive charts, benchmark explanation, and downloads."""
    job = get_object_or_404(AnalysisJob, id=job_id, user=request.user)
    quota = get_available_quota_options(request.user)
    context = _build_job_status_context(job)

    summary = job.sentiment_summary if isinstance(job.sentiment_summary, dict) else {}
    raw_counts = summary.get("counts") if isinstance(summary.get("counts"), dict) else {}
    raw_percentages = summary.get("percentages") if isinstance(summary.get("percentages"), dict) else {}
    counts = {label: int(raw_counts.get(label, 0)) for label in SENTIMENT_LABELS}
    percentages = {label: float(raw_percentages.get(label, 0.0)) for label in SENTIMENT_LABELS}

    benchmark = summary.get("benchmark") if isinstance(summary.get("benchmark"), dict) else {}
    benchmark_accuracy = benchmark.get("accuracy", MODEL_BENCHMARK_METADATA["accuracy"])
    benchmark_f1 = benchmark.get("f1_macro", MODEL_BENCHMARK_METADATA["f1_macro"])
    benchmark_dataset = benchmark.get("dataset", MODEL_BENCHMARK_METADATA["dataset"])
    benchmark_model = benchmark.get("model_name", MODEL_BENCHMARK_METADATA["model_name"])

    def _parse_kw(raw_list) -> list[dict]:
        return [
            {"word": str(item[0]), "count": int(item[1])}
            for item in (raw_list or [])[:15]
            if isinstance(item, (list, tuple)) and len(item) >= 2
        ]

    high_conf_ratio = summary.get("high_confidence_ratio")
    top_keywords = _parse_kw(summary.get("top_keywords"))
    top_keywords_positive = _parse_kw(summary.get("top_keywords_positive"))
    top_keywords_negative = _parse_kw(summary.get("top_keywords_negative"))
    top_phrases_positive = [
        {"phrase": str(item[0]), "count": int(item[1])}
        for item in (summary.get("top_phrases_positive") or [])[:10]
        if isinstance(item, (list, tuple)) and len(item) >= 2
    ]
    top_phrases_negative = [
        {"phrase": str(item[0]), "count": int(item[1])}
        for item in (summary.get("top_phrases_negative") or [])[:10]
        if isinstance(item, (list, tuple)) and len(item) >= 2
    ]

    tone_by_label = {"Positif": "positive", "Netral": "neutral", "Negatif": "negative"}
    rep_comments_raw = summary.get("representative_comments") or []
    representative_comments = []
    for item in rep_comments_raw[:5]:
        if not isinstance(item, dict):
            continue
        text_val = str(item.get("text") or "").strip()
        if not text_val:
            continue
        sent_label = str(item.get("sentiment") or "").strip()
        conf_raw = item.get("confidence_score")
        conf_pct = f"{_format_id_decimal(float(conf_raw) * 100)}%" if conf_raw is not None else None
        representative_comments.append(
            {
                "sentiment": sent_label,
                "tone": tone_by_label.get(sent_label, "neutral"),
                "text": text_val,
                "confidence_pct": conf_pct,
            }
        )

    has_full_csv = bool(job.labeled_csv_path or job.raw_csv_path)
    full_csv_asset_type = "full_csv" if job.labeled_csv_path else "raw_csv"

    assets_expired = bool(
        job.status == AnalysisJob.Status.COMPLETED
        and not has_full_csv
        and (job.assets_expired_at is not None and job.assets_expired_at <= timezone.now())
    )

    sentiment_cards = [
        {
            "label": "Positif",
            "count": counts["Positif"],
            "count_display": _format_id_int(counts["Positif"]),
            "pct_display": f"{_format_id_decimal(percentages['Positif'])}%",
            "tone": "positive",
        },
        {
            "label": "Netral",
            "count": counts["Netral"],
            "count_display": _format_id_int(counts["Netral"]),
            "pct_display": f"{_format_id_decimal(percentages['Netral'])}%",
            "tone": "neutral",
        },
        {
            "label": "Negatif",
            "count": counts["Negatif"],
            "count_display": _format_id_int(counts["Negatif"]),
            "pct_display": f"{_format_id_decimal(percentages['Negatif'])}%",
            "tone": "negative",
        },
    ]

    chart_payload = {
        "labels": list(SENTIMENT_LABELS),
        "counts": [counts[label] for label in SENTIMENT_LABELS],
        "percentages": [percentages[label] for label in SENTIMENT_LABELS],
        "colors": ["#059669", "#64748B", "#DC2626"],
    }

    thesis_drafts = {}
    if job.status == AnalysisJob.Status.COMPLETED:
        thesis_drafts = build_thesis_drafts(
            platform=job.platform,
            source_title=job.source_title or job.source_id,
            source_url=_safe_http_url(job.source_url),
            sort_order=job.sort_order,
            raw_count=job.raw_count,
            duplicate_removed_count=job.duplicate_removed_count,
            empty_removed_count=job.empty_removed_count,
            clean_count=job.clean_count,
            counts=counts,
            percentages=percentages,
            avg_confidence=job.avg_confidence,
            high_confidence_ratio=high_conf_ratio,
            top_keywords=top_keywords,
            top_keywords_positive=top_keywords_positive,
            top_keywords_negative=top_keywords_negative,
            top_phrases_positive=top_phrases_positive,
            top_phrases_negative=top_phrases_negative,
            representative_comments=representative_comments,
            benchmark={
                "model_name": benchmark_model,
                "dataset": benchmark_dataset,
                "accuracy": benchmark_accuracy,
                "f1_macro": benchmark_f1,
            },
        )

    context.update(
        {
            "quota": quota,
            "active_nav": "history",
            "safe_source_url": _safe_http_url(job.source_url),
            "quota_source_label": QUOTA_SOURCE_LABELS.get(job.quota_source, job.quota_source),
            "sort_order_label": "Terbaru" if job.sort_order == AnalysisJob.SortOrder.NEWEST else "Paling Relevan",
            "max_comments_display": _format_id_int(job.max_comments),
            "raw_count_display": _format_id_int(job.raw_count),
            "dup_removed_display": _format_id_int(job.duplicate_removed_count),
            "empty_removed_display": _format_id_int(job.empty_removed_count),
            "clean_count_display": _format_id_int(job.clean_count),
            "sentiment_cards": sentiment_cards,
            "chart_payload": chart_payload,
            "benchmark_model": benchmark_model,
            "benchmark_dataset": benchmark_dataset,
            "benchmark_accuracy_display": f"{_format_id_decimal(benchmark_accuracy)}%",
            "benchmark_f1_display": f"{_format_id_decimal(benchmark_f1)}%",
            "avg_confidence_score_display": _format_id_decimal(job.avg_confidence, places=4) if job.avg_confidence is not None else "-",
            "avg_confidence_pct_display": f"{_format_id_decimal(job.avg_confidence * 100)}%" if job.avg_confidence is not None else "-",
            "high_confidence_ratio_display": f"{_format_id_decimal(high_conf_ratio)}%" if high_conf_ratio is not None else "-",
            "top_keywords": top_keywords,
            "top_keywords_positive": top_keywords_positive,
            "top_keywords_negative": top_keywords_negative,
            "top_phrases_positive": top_phrases_positive,
            "top_phrases_negative": top_phrases_negative,
            "representative_comments": representative_comments,
            "bab4_summary": job.bab4_summary,
            "thesis_bab3": thesis_drafts.get("bab3", ""),
            "thesis_bab4": thesis_drafts.get("bab4", ""),
            "assets_expired": assets_expired,
            "has_full_csv": has_full_csv,
            "full_csv_asset_type": full_csv_asset_type,
            "has_chart_png": bool(job.chart_dist_png_path),
            "has_wordcloud_png": bool(job.wordcloud_png_path),
            "has_wordcloud_pos_png": bool(job.wordcloud_pos_png_path),
            "has_wordcloud_neg_png": bool(job.wordcloud_neg_png_path),
        }
    )
    return render(request, "dashboard/job_detail.html", context)


@login_required
@require_GET
def job_status(request, job_id):
    """Return HTMX status partial for owner-only polling and refresh once finished."""
    job = get_object_or_404(AnalysisJob, id=job_id, user=request.user)
    response = render(
        request,
        "dashboard/partials/job_status.html",
        _build_job_status_context(job),
    )
    if request.headers.get("HX-Request") == "true" and job.status not in ACTIVE_JOB_STATUSES:
        response["HX-Refresh"] = "true"
    return response


@login_required
@require_GET
def download_asset(request, job_id, asset_type):
    """Serve private CSV or PNG job assets exclusively to the owning user with no-store caching."""
    job = get_object_or_404(AnalysisJob, id=job_id, user=request.user)
    file_path, content_type = _resolve_asset_file(job, asset_type)
    download_name = f"apakatapublik-{str(job.id)[:8]}-{file_path.name}"
    inline_requested = request.GET.get("inline") == "1" and asset_type in (
        "chart_dist_png",
        "wordcloud_png",
        "wordcloud_pos_png",
        "wordcloud_neg_png",
    )
    response = FileResponse(
        file_path.open("rb"),
        as_attachment=not inline_requested,
        filename=download_name,
        content_type=content_type,
    )
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
@require_GET
def history(request):
    """List the authenticated user's past and running analysis jobs."""
    quota = get_available_quota_options(request.user)
    jobs_qs = AnalysisJob.objects.filter(user=request.user).order_by("-created_at")
    paginator = Paginator(jobs_qs, 15)
    page_obj = paginator.get_page(request.GET.get("page"))

    job_rows = [
        {
            "job": job,
            "platform_label": PLATFORM_LABELS.get(job.platform, job.platform),
            "stage_label": STAGE_LABELS.get(job.status, job.status),
            "is_active": job.status in ACTIVE_JOB_STATUSES,
            "clean_count_display": _format_id_int(job.clean_count),
            "raw_count_display": _format_id_int(job.raw_count),
            "dominant_sentiment": _dominant_sentiment(job.sentiment_summary),
        }
        for job in page_obj.object_list
    ]

    has_active_jobs = any(row["is_active"] for row in job_rows)

    return render(
        request,
        "dashboard/history.html",
        {
            "quota": quota,
            "active_nav": "history",
            "page_obj": page_obj,
            "job_rows": job_rows,
            "has_active_jobs": has_active_jobs,
        },
    )


@require_GET
def demo_preview(request):
    """Render public complete example analysis result without requiring login."""
    quota = get_available_quota_options(request.user) if request.user.is_authenticated else None
    context = build_demo_context()
    context["quota"] = quota
    context["active_nav"] = "demo"
    return render(request, "dashboard/demo.html", context)


@login_required
@require_http_methods(["GET", "POST"])
def delete_account(request):
    """Self-service UU PDP account & data deletion with non-PII trial-abuse protection."""
    quota = get_available_quota_options(request.user)
    if request.method == "POST":
        if request.user.is_staff or request.user.is_superuser:
            messages.error(
                request,
                "Akun Admin atau Super Admin tidak dapat dihapus melalui halaman ini demi keamanan sistem.",
            )
            return redirect("dashboard:delete_account")

        confirm_word = (request.POST.get("confirm_text") or "").strip().upper()
        if confirm_word != "HAPUS":
            messages.error(request, 'Ketik kata "HAPUS" secara tepat untuk mengonfirmasi penghapusan akun.')
            return redirect("dashboard:delete_account")

        user = request.user
        storage_root = Path(settings.PRIVATE_STORAGE_ROOT).resolve()
        job_ids = list(AnalysisJob.objects.filter(user=user).values_list("id", flat=True))

        with transaction.atomic():
            record_deleted_trial_user(user)
            user_pk = user.pk
            logout(request)
            get_user_model().objects.filter(pk=user_pk).delete()

        for job_id in job_ids:
            job_dir = (storage_root / str(job_id)).resolve()
            if job_dir.is_relative_to(storage_root) and job_dir.exists():
                shutil.rmtree(job_dir, ignore_errors=True)

        messages.success(
            request,
            "Akun, seluruh riwayat analisis, dan berkas CSV/PNG Anda telah dihapus secara permanen.",
        )
        return redirect("account_login")

    return render(
        request,
        "dashboard/delete_account_confirm.html",
        {"quota": quota},
    )


@require_GET
def terms(request):
    """Render public Terms of Service page for merchant compliance."""
    quota = get_available_quota_options(request.user) if request.user.is_authenticated else None
    return render(
        request,
        "dashboard/legal_terms.html",
        {"quota": quota},
    )


@require_GET
def privacy(request):
    """Render public Privacy Policy page for merchant compliance."""
    quota = get_available_quota_options(request.user) if request.user.is_authenticated else None
    return render(
        request,
        "dashboard/legal_privacy.html",
        {"quota": quota},
    )

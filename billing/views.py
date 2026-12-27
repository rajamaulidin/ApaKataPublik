import json
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from django_ratelimit.decorators import ratelimit

from analyzer.formatting import fmt_id_dec as _fmt_id_dec, fmt_id_int as _format_idr
from billing.analytics import build_conversion_analytics
from billing.constants import PACKAGES, STOREFRONT_PACKAGE_CODES
from billing.doku import (
    DokuError,
    check_order_status,
    create_checkout_session,
    settle_webhook_notification,
    verify_doku_signature,
)
from billing.models import PaymentOrder
from billing.quota import get_available_quota_options

PENDING_REUSE_MINUTES = 25


_PACKAGE_DISPLAY_META = {
    "CREDIT_1": {
        "unit": "/ 1x analisis",
        "cta": "Berlangganan",
        "featured": False,
        "badge": "",
        "subtitle": "Cocok untuk coba skala besar 1 tautan.",
        "bullets": [
            "+1 kredit analisis (Rp 9.000/analisis)",
            "Maksimal 5.000 komentar per analisis",
            "Kredit aktif selamanya tanpa masa hangus",
            "Termasuk 1 CSV lengkap (tahap 1 hingga berlabel), Word Cloud Positif/Negatif 300 DPI, dan Draf Skripsi Bab III & IV",
        ],
    },
    "RISET_5": {
        "unit": "/ 5x analisis",
        "cta": "Berlangganan",
        "featured": True,
        "badge": "Rekomendasi Riset · Hemat 44%",
        "subtitle": "Paling pas untuk skripsi dan revisi bertahap.",
        "bullets": [
            "+5 kredit analisis (Rp 5.000/analisis, hemat Rp 20.000)",
            "Maksimal 5.000 komentar per analisis",
            "Kredit aktif selamanya, aman untuk riset dan revisi bertahap",
            "Termasuk 1 CSV lengkap (tahap 1 hingga berlabel), Word Cloud Positif/Negatif 300 DPI, dan Draf Skripsi Bab III & IV",
        ],
    },
    "PRO_20": {
        "unit": "/ 20x analisis",
        "cta": "Berlangganan",
        "featured": False,
        "badge": "",
        "subtitle": "Hemat 58% untuk proyek riset besar atau tim.",
        "bullets": [
            "+20 kredit analisis (Rp 3.750/analisis, hemat Rp 105.000)",
            "Maksimal 5.000 komentar per analisis",
            "Kredit aktif selamanya untuk pemakaian jangka panjang",
            "Termasuk 1 CSV lengkap (tahap 1 hingga berlabel), Word Cloud Positif/Negatif 300 DPI, dan Draf Skripsi Bab III & IV",
        ],
    },
}


@login_required
@require_GET
def pricing(request):
    """Render the Langganan page with QRIS-only credit packages and active quota summary."""
    packages = []
    for code in STOREFRONT_PACKAGE_CODES:
        pkg = PACKAGES[code]
        meta = _PACKAGE_DISPLAY_META[code]
        packages.append(
            {
                **pkg,
                **meta,
                "price_display": _format_idr(pkg["amount_idr"]),
            }
        )
    quota = get_available_quota_options(request.user)
    raw_orders = PaymentOrder.objects.filter(user=request.user)[:5]
    local_sim_enabled = bool(
        settings.DEBUG
        and getattr(settings, "LOCAL_PAYMENT_SIMULATION", False)
        and (not settings.DOKU_CLIENT_ID or not settings.DOKU_SECRET_KEY)
    )
    doku_live_configured = bool(settings.DOKU_CLIENT_ID and settings.DOKU_SECRET_KEY)
    reuse_cutoff = timezone.now() - timedelta(minutes=PENDING_REUSE_MINUTES)
    orders = [
        {
            "invoice_number": o.invoice_number,
            "package_name": PACKAGES.get(o.package_code, {}).get("name", o.package_code),
            "amount_display": _format_idr(o.amount_idr),
            "status": o.status,
            "created_at": o.created_at,
            "payment_url": o.payment_url,
            "can_resume": (
                o.status == PaymentOrder.Status.PENDING
                and bool(o.payment_url)
                and o.created_at >= reuse_cutoff
            ),
            "can_check_status": (
                o.status == PaymentOrder.Status.PENDING and doku_live_configured
            ),
        }
        for o in raw_orders
    ]
    return render(
        request,
        "billing/pricing.html",
        {
            "packages": packages,
            "quota": quota,
            "orders": orders,
            "local_sim_enabled": local_sim_enabled,
        },
    )


@login_required
@require_POST
@ratelimit(key="user", rate="10/m", block=True)
def checkout_create(request, package_code: str):
    """Create a pending PaymentOrder, request a QRIS checkout session, and redirect."""
    if package_code not in STOREFRONT_PACKAGE_CODES:
        raise Http404("Paket tidak ditemukan.")
    package = PACKAGES.get(package_code)
    if package is None:
        raise Http404("Paket tidak ditemukan.")

    reuse_cutoff = timezone.now() - timedelta(minutes=PENDING_REUSE_MINUTES)
    existing_pending = (
        PaymentOrder.objects.filter(
            user=request.user,
            package_code=package["code"],
            status=PaymentOrder.Status.PENDING,
            created_at__gte=reuse_cutoff,
        )
        .exclude(payment_url="")
        .order_by("-created_at")
        .first()
    )
    if existing_pending is not None:
        return redirect(existing_pending.payment_url)

    invoice_number = f"AKP-{timezone.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8].upper()}"
    order = PaymentOrder.objects.create(
        user=request.user,
        invoice_number=invoice_number,
        package_code=package["code"],
        amount_idr=package["amount_idr"],
        status=PaymentOrder.Status.PENDING,
    )

    if (
        settings.DEBUG
        and getattr(settings, "LOCAL_PAYMENT_SIMULATION", False)
        and (not settings.DOKU_CLIENT_ID or not settings.DOKU_SECRET_KEY)
    ):
        sim_url = reverse("billing:simulate_qris", kwargs={"invoice_number": order.invoice_number})
        order.payment_url = request.build_absolute_uri(sim_url)
        order.save(update_fields=["payment_url"])
        return redirect(sim_url)

    return_url = request.build_absolute_uri(reverse("billing:pricing"))
    try:
        payment_url = create_checkout_session(order, return_url)
    except (DokuError, requests.RequestException):
        order.status = PaymentOrder.Status.FAILED
        order.save(update_fields=["status"])
        messages.error(request, "Gagal membuat halaman pembayaran QRIS. Silakan coba beberapa saat lagi.")
        return redirect("billing:pricing")

    return redirect(payment_url)


@login_required
@require_GET
def resume_payment(request, invoice_number: str):
    """Redirect the order owner to an active PENDING QRIS checkout session without exposing gateway URLs in HTML."""
    order = get_object_or_404(PaymentOrder, invoice_number=invoice_number, user=request.user)
    reuse_cutoff = timezone.now() - timedelta(minutes=PENDING_REUSE_MINUTES)
    if (
        order.status != PaymentOrder.Status.PENDING
        or not order.payment_url
        or order.created_at < reuse_cutoff
    ):
        messages.warning(
            request,
            f"Sesi pembayaran QRIS untuk invoice {order.invoice_number} sudah tidak aktif. Silakan buat transaksi baru.",
        )
        return redirect("billing:pricing")
    return redirect(order.payment_url)


@login_required
@require_POST
@ratelimit(key="user", rate="10/m", block=True)
def check_payment_status(request, invoice_number: str):
    """Actively query DOKU Check Status API for a user's pending order and reconcile credits."""
    order = get_object_or_404(PaymentOrder, invoice_number=invoice_number, user=request.user)
    if order.status == PaymentOrder.Status.PAID:
        messages.success(
            request,
            f"Pembayaran untuk invoice {order.invoice_number} sudah lunas dan saldo kredit telah masuk.",
        )
        return redirect("billing:pricing")

    if not settings.DOKU_CLIENT_ID or not settings.DOKU_SECRET_KEY:
        messages.info(
            request,
            "Pengecekan status otomatis memerlukan konfigurasi gerbang pembayaran aktif.",
        )
        return redirect("billing:pricing")

    try:
        status_code, body = check_order_status(order)
    except (DokuError, requests.RequestException):
        messages.error(
            request,
            "Gagal memeriksa status pembayaran ke penyedia QRIS. Silakan coba lagi sebentar lagi.",
        )
        return redirect("billing:pricing")

    result_status = str(body.get("status") or "").lower()
    if status_code == 200 and result_status in ("paid", "already_paid"):
        messages.success(
            request,
            f"Pembayaran invoice {order.invoice_number} terkonfirmasi lunas! Saldo kredit telah ditambahkan.",
        )
    elif result_status == "expired":
        messages.warning(
            request,
            f"Invoice {order.invoice_number} sudah kedaluwarsa. Silakan buat transaksi baru bila masih membutuhkan kredit.",
        )
    elif result_status == "failed":
        messages.error(
            request,
            f"Pembayaran invoice {order.invoice_number} gagal diproses.",
        )
    else:
        messages.info(
            request,
            f"Invoice {order.invoice_number} masih menunggu pembayaran QRIS. Jika baru saja membayar, tunggu 1 menit lalu cek ulang.",
        )
    return redirect("billing:pricing")


@login_required
@require_http_methods(["GET", "POST"])
def simulate_qris(request, invoice_number: str):
    """Local-only interactive QRIS checkout simulator (strictly requires DEBUG and LOCAL_PAYMENT_SIMULATION)."""
    if not (settings.DEBUG and getattr(settings, "LOCAL_PAYMENT_SIMULATION", False)):
        raise Http404("Halaman tidak ditemukan.")

    order = get_object_or_404(PaymentOrder, invoice_number=invoice_number, user=request.user)
    package = PACKAGES.get(order.package_code, {})

    if request.method == "POST":
        tx_status = (request.POST.get("tx_status") or "").strip().upper()
        if tx_status not in ("SUCCESS", "EXPIRED", "FAILED"):
            messages.error(request, "Status simulasi pembayaran tidak valid.")
            return redirect("billing:simulate_qris", invoice_number=order.invoice_number)

        payload = {
            "order": {
                "invoice_number": order.invoice_number,
                "amount": order.amount_idr,
            },
            "transaction": {
                "status": tx_status,
                "payment_channel": "QRIS",
                "simulated": True,
            },
        }
        status_code, _ = settle_webhook_notification(
            invoice_number=order.invoice_number,
            amount=Decimal(order.amount_idr),
            tx_status=tx_status,
            payload=payload,
        )
        if status_code != 200:
            messages.error(request, "Gagal memproses simulasi pembayaran QRIS.")
        elif tx_status == "SUCCESS":
            messages.success(
                request,
                f"Pembayaran QRIS untuk invoice {order.invoice_number} berhasil! Kuota/langganan Anda langsung aktif.",
            )
        elif tx_status == "EXPIRED":
            messages.warning(
                request,
                f"Simulasi: invoice {order.invoice_number} ditandai kedaluwarsa. Kuota tidak berubah.",
            )
        else:
            messages.error(
                request,
                f"Simulasi: pembayaran invoice {order.invoice_number} gagal. Kuota tidak berubah.",
            )
        return redirect("billing:pricing")

    return render(
        request,
        "billing/simulate_qris.html",
        {
            "order": order,
            "package_name": package.get("name", order.package_code),
            "amount_display": _format_idr(order.amount_idr),
        },
    )


@csrf_exempt
@require_POST
def doku_webhook(request):
    """Verify HMAC-SHA256 webhook signature and settle payment order idempotently."""
    raw_body = request.body
    webhook_max_age = None if settings.DEBUG else 900
    if not verify_doku_signature(
        request.headers,
        raw_body,
        request.path,
        settings.DOKU_SECRET_KEY,
        expected_client_id=settings.DOKU_CLIENT_ID,
        max_age_seconds=webhook_max_age,
    ):
        return JsonResponse({"error": "Invalid signature"}, status=403)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    if not isinstance(payload, dict):
        return JsonResponse({"error": "Invalid payload"}, status=400)

    order_data = payload.get("order") or {}
    tx_data = payload.get("transaction") or {}
    if not isinstance(order_data, dict) or not isinstance(tx_data, dict):
        return JsonResponse({"error": "Invalid payload structure"}, status=400)

    invoice_number = order_data.get("invoice_number")
    raw_amount = order_data.get("amount")
    if raw_amount is None:
        raw_amount = tx_data.get("amount")

    if not invoice_number or isinstance(raw_amount, bool) or raw_amount is None:
        return JsonResponse({"error": "Missing invoice_number or amount"}, status=400)

    try:
        amount = Decimal(str(raw_amount))
    except (InvalidOperation, ValueError):
        return JsonResponse({"error": "Invalid amount"}, status=400)

    tx_status = str(tx_data.get("status", ""))
    status_code, body = settle_webhook_notification(
        invoice_number=str(invoice_number),
        amount=amount,
        tx_status=tx_status,
        payload=payload,
    )
    return JsonResponse(body, status=status_code)


def _format_id_pct(value: float) -> str:
    return f"{_fmt_id_dec(value, places=2)}%"


@staff_member_required(login_url=reverse_lazy("admin:login"))
@require_GET
def admin_analytics(request):
    """Staff-only conversion & revenue analytics dashboard (free trial -> single vs bundle)."""
    metrics = build_conversion_analytics()
    package_rows = [
        {
            **row,
            "pct_of_trial_display": _format_id_pct(row["pct_of_trial"]),
            "pct_of_buyers_display": _format_id_pct(row["pct_of_buyers"]),
            "revenue_display": _format_idr(row["revenue_idr"]),
        }
        for row in metrics["package_rows"]
    ]
    return render(
        request,
        "billing/admin_analytics.html",
        {
            "metrics": metrics,
            "package_rows": package_rows,
            "trial_to_paid_rate_display": _format_id_pct(metrics["trial_to_paid_rate"]),
            "overall_paid_rate_display": _format_id_pct(metrics["overall_paid_rate"]),
            "repeat_buyer_rate_display": _format_id_pct(metrics["repeat_buyer_rate"]),
            "first_single_pct_trial_display": _format_id_pct(metrics["first_single_pct_of_trial"]),
            "first_single_pct_conv_display": _format_id_pct(metrics["first_single_pct_of_converted"]),
            "first_bundle_pct_trial_display": _format_id_pct(metrics["first_bundle_pct_of_trial"]),
            "first_bundle_pct_conv_display": _format_id_pct(metrics["first_bundle_pct_of_converted"]),
            "gross_revenue_display": _format_idr(metrics["gross_revenue_idr"]),
            "estimated_fee_display": _format_idr(metrics["estimated_fee_idr"]),
            "estimated_net_display": _format_idr(metrics["estimated_net_idr"]),
            "quota": get_available_quota_options(request.user),
        },
    )

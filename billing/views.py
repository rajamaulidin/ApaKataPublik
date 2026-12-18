import json
import uuid
from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from billing.constants import PACKAGES
from billing.doku import DokuError, create_checkout_session, settle_webhook_notification, verify_doku_signature
from billing.models import PaymentOrder
from billing.quota import get_available_quota_options


def _format_idr(value: int) -> str:
    return f"{value:,}".replace(",", ".")


_PACKAGE_DISPLAY_META = {
    "CREDIT_1": {
        "unit": "/ sekali pakai",
        "cta": "Beli 1x Kredit via QRIS",
        "featured": False,
        "badge": "",
        "bullets": [
            "+1 kredit analisis siap pakai",
            "Maksimal 3.000 komentar per analisis",
            "Kredit tidak memiliki batas kedaluwarsa",
            "Pembayaran instan melalui QRIS",
        ],
    },
    "WEEKLY": {
        "unit": "/ 7 hari",
        "cta": "Pilih Mingguan via QRIS",
        "featured": False,
        "badge": "",
        "bullets": [
            "Masa aktif 7 hari penuh (ditambahkan ke masa aktif berjalan)",
            "Maksimal 5.000 komentar per analisis",
            "Hingga 5 analisis per hari (reset pukul 00:00 WIB)",
            "Pembayaran instan melalui QRIS",
        ],
    },
    "MONTHLY": {
        "unit": "/ 30 hari",
        "cta": "Pilih Bulanan via QRIS",
        "featured": True,
        "badge": "Paling Hemat",
        "bullets": [
            "Masa aktif 30 hari penuh (cocok untuk olah data Bab 4)",
            "Maksimal 5.000 komentar per analisis",
            "Hingga 5 analisis per hari (reset pukul 00:00 WIB)",
            "Pembayaran instan melalui QRIS",
        ],
    },
}


@login_required
@require_GET
def pricing(request):
    """Render the Langganan page with QRIS-only packages and active quota summary."""
    packages = []
    for code in ("CREDIT_1", "WEEKLY", "MONTHLY"):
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
    orders = [
        {
            "invoice_number": o.invoice_number,
            "package_name": PACKAGES.get(o.package_code, {}).get("name", o.package_code),
            "amount_display": _format_idr(o.amount_idr),
            "status": o.status,
            "created_at": o.created_at,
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
        },
    )


@login_required
@require_POST
@ratelimit(key="user", rate="10/m", block=True)
def checkout_create(request, package_code: str):
    """Create a pending PaymentOrder, request a QRIS checkout session, and redirect."""
    package = PACKAGES.get(package_code)
    if package is None:
        raise Http404("Paket tidak ditemukan.")

    invoice_number = f"AKP-{timezone.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8].upper()}"
    order = PaymentOrder.objects.create(
        user=request.user,
        invoice_number=invoice_number,
        package_code=package["code"],
        amount_idr=package["amount_idr"],
        status=PaymentOrder.Status.PENDING,
    )

    return_url = request.build_absolute_uri(reverse("billing:pricing"))
    try:
        payment_url = create_checkout_session(order, return_url)
    except (DokuError, requests.RequestException):
        order.status = PaymentOrder.Status.FAILED
        order.save(update_fields=["status"])
        messages.error(request, "Gagal membuat halaman pembayaran QRIS. Silakan coba beberapa saat lagi.")
        return redirect("billing:pricing")

    return redirect(payment_url)


@csrf_exempt
@require_POST
def doku_webhook(request):
    """Verify HMAC-SHA256 webhook signature and settle payment order idempotently."""
    raw_body = request.body
    if not verify_doku_signature(
        request.headers,
        raw_body,
        request.path,
        settings.DOKU_SECRET_KEY,
        expected_client_id=settings.DOKU_CLIENT_ID,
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

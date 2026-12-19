import base64
import hashlib
import hmac
import json
import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from urllib.parse import urlparse

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from billing.constants import PACKAGES, PAYMENT_DUE_MINUTES
from billing.models import CreditLedger, PaymentOrder

DOKU_CHECKOUT_PATH = "/checkout/v1/payment"
DOKU_STATUS_PATH_TEMPLATE = "/orders/v1/status/{invoice_number}"
ALLOWED_DOKU_ROOT_DOMAIN = "doku.com"


def _validate_doku_payment_url(payment_url: str) -> str:
    """Ensure DOKU checkout redirect URL uses HTTPS on an official doku.com host."""
    cleaned = payment_url.strip()
    parsed = urlparse(cleaned)
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https":
        raise DokuError("DOKU Checkout payment.url must use https://")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise DokuError("DOKU Checkout payment.url contains forbidden credentials")
    if hostname != ALLOWED_DOKU_ROOT_DOMAIN and not hostname.endswith(f".{ALLOWED_DOKU_ROOT_DOMAIN}"):
        raise DokuError("DOKU Checkout payment.url host is outside doku.com")
    return cleaned


def _parse_iso_timestamp(raw_ts: str) -> datetime | None:
    try:
        cleaned = raw_ts.strip()
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        parsed = datetime.fromisoformat(cleaned)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=dt_timezone.utc)
        return parsed.astimezone(dt_timezone.utc)
    except (ValueError, TypeError):
        return None


class DokuError(Exception):
    """Raised when DOKU Checkout session creation fails or returns an invalid payload."""


def generate_doku_signature(
    client_id: str,
    request_id: str,
    request_timestamp: str,
    request_target: str,
    raw_body: bytes | str,
    secret_key: str,
) -> tuple[str, str]:
    """Compute DOKU Checkout v1 SHA-256 Digest and HMAC-SHA256 Signature header value."""
    body_bytes = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
    digest = base64.b64encode(hashlib.sha256(body_bytes).digest()).decode("ascii")
    component = "\n".join(
        [
            f"Client-Id:{client_id}",
            f"Request-Id:{request_id}",
            f"Request-Timestamp:{request_timestamp}",
            f"Request-Target:{request_target}",
            f"Digest:{digest}",
        ]
    )
    mac = hmac.new(secret_key.encode("utf-8"), component.encode("utf-8"), hashlib.sha256).digest()
    signature = "HMACSHA256=" + base64.b64encode(mac).decode("ascii")
    return digest, signature


def generate_doku_get_signature(
    client_id: str,
    request_id: str,
    request_timestamp: str,
    request_target: str,
    secret_key: str,
) -> str:
    """Compute DOKU Checkout v1 GET HMAC-SHA256 Signature header (without Digest)."""
    component = "\n".join(
        [
            f"Client-Id:{client_id}",
            f"Request-Id:{request_id}",
            f"Request-Timestamp:{request_timestamp}",
            f"Request-Target:{request_target}",
        ]
    )
    mac = hmac.new(secret_key.encode("utf-8"), component.encode("utf-8"), hashlib.sha256).digest()
    return "HMACSHA256=" + base64.b64encode(mac).decode("ascii")


def verify_doku_signature(
    headers: Mapping[str, str],
    raw_body: bytes | str,
    request_target: str,
    secret_key: str,
    expected_client_id: str | None = None,
    max_age_seconds: int | None = None,
) -> bool:
    """Verify incoming DOKU Client-Id, optional timestamp freshness, and HMAC-SHA256 signature."""
    if not secret_key:
        return False

    lowered = {str(k).lower(): v for k, v in headers.items()}
    client_id = lowered.get("client-id", "")
    request_id = lowered.get("request-id", "")
    request_timestamp = lowered.get("request-timestamp", "")
    provided_signature = lowered.get("signature", "")

    if not all((client_id, request_id, request_timestamp, provided_signature)):
        return False

    if max_age_seconds is not None:
        parsed_ts = _parse_iso_timestamp(str(request_timestamp))
        if parsed_ts is None:
            return False
        age = abs((timezone.now().astimezone(dt_timezone.utc) - parsed_ts).total_seconds())
        if age > max_age_seconds:
            return False

    if expected_client_id:
        try:
            client_ok = hmac.compare_digest(
                str(expected_client_id).encode("utf-8"),
                str(client_id).encode("utf-8"),
            )
        except UnicodeEncodeError:
            return False
        if not client_ok:
            return False

    _, expected_signature = generate_doku_signature(
        client_id=str(client_id),
        request_id=str(request_id),
        request_timestamp=str(request_timestamp),
        request_target=request_target,
        raw_body=raw_body,
        secret_key=secret_key,
    )
    try:
        provided_bytes = str(provided_signature).encode("utf-8")
    except UnicodeEncodeError:
        return False
    return hmac.compare_digest(expected_signature.encode("utf-8"), provided_bytes)


def create_checkout_session(order: PaymentOrder, return_url: str) -> str:
    """Create a QRIS-only DOKU Checkout v1 session, persist payment_url, and return it."""
    client_id = settings.DOKU_CLIENT_ID
    secret_key = settings.DOKU_SECRET_KEY
    if not client_id or not secret_key:
        raise DokuError("DOKU credentials are not configured")

    package = PACKAGES.get(order.package_code, {})
    customer_name = (order.user.get_full_name() or order.user.username or "Pengguna ApaKataPublik")[:50]
    customer_email = order.user.email or f"user-{order.user_id}@apakata.local"

    payload = {
        "order": {
            "amount": int(order.amount_idr),
            "invoice_number": order.invoice_number,
            "currency": "IDR",
            "callback_url": return_url,
            "line_items": [
                {
                    "name": package.get("name", order.package_code),
                    "price": int(order.amount_idr),
                    "quantity": 1,
                }
            ],
        },
        "payment": {
            "payment_due_date": PAYMENT_DUE_MINUTES,
            "payment_method_types": list(getattr(settings, "DOKU_PAYMENT_METHOD_TYPES", None) or ["QRIS"]),
        },
        "customer": {
            "id": str(order.user_id),
            "name": customer_name,
            "email": customer_email,
        },
    }

    raw_body_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    request_id = str(uuid.uuid4())
    request_timestamp = timezone.now().astimezone(dt_timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    _, signature = generate_doku_signature(
        client_id=client_id,
        request_id=request_id,
        request_timestamp=request_timestamp,
        request_target=DOKU_CHECKOUT_PATH,
        raw_body=raw_body_bytes,
        secret_key=secret_key,
    )

    headers = {
        "Client-Id": client_id,
        "Request-Id": request_id,
        "Request-Timestamp": request_timestamp,
        "Signature": signature,
        "Content-Type": "application/json",
    }

    endpoint = f"{settings.DOKU_BASE_URL.rstrip('/')}{DOKU_CHECKOUT_PATH}"
    response = requests.post(endpoint, data=raw_body_bytes, headers=headers, timeout=15)
    response.raise_for_status()

    try:
        data = response.json()
    except ValueError as exc:
        raise DokuError("DOKU Checkout returned invalid JSON") from exc

    if not isinstance(data, dict):
        raise DokuError("DOKU Checkout response must be a JSON object")

    response_obj = data.get("response")
    nested_payment = response_obj.get("payment") if isinstance(response_obj, dict) else None
    top_payment = data.get("payment")
    payment_obj = (
        nested_payment
        if isinstance(nested_payment, dict)
        else (top_payment if isinstance(top_payment, dict) else None)
    )
    payment_url = payment_obj.get("url") if isinstance(payment_obj, dict) else None
    if not isinstance(payment_url, str) or not payment_url.strip():
        raise DokuError("DOKU Checkout response did not include payment.url")

    validated_url = _validate_doku_payment_url(payment_url)
    order.payment_url = validated_url
    order.save(update_fields=["payment_url"])
    return validated_url


def check_order_status(order: PaymentOrder) -> tuple[int, dict]:
    """Query DOKU Check Status API for an order and idempotently settle terminal states."""
    client_id = settings.DOKU_CLIENT_ID
    secret_key = settings.DOKU_SECRET_KEY
    if not client_id or not secret_key:
        raise DokuError("DOKU credentials are not configured")

    request_target = DOKU_STATUS_PATH_TEMPLATE.format(invoice_number=order.invoice_number)
    request_id = str(uuid.uuid4())
    request_timestamp = timezone.now().astimezone(dt_timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    signature = generate_doku_get_signature(
        client_id=client_id,
        request_id=request_id,
        request_timestamp=request_timestamp,
        request_target=request_target,
        secret_key=secret_key,
    )

    headers = {
        "Client-Id": client_id,
        "Request-Id": request_id,
        "Request-Timestamp": request_timestamp,
        "Signature": signature,
    }
    endpoint = f"{settings.DOKU_BASE_URL.rstrip('/')}{request_target}"
    response = requests.get(endpoint, headers=headers, timeout=15)
    if response.status_code == 404:
        return 200, {"status": "pending", "doku_status": "NOT_FOUND"}
    response.raise_for_status()

    try:
        data = response.json()
    except ValueError as exc:
        raise DokuError("DOKU Check Status returned invalid JSON") from exc

    if not isinstance(data, dict):
        raise DokuError("DOKU Check Status response must be a JSON object")

    tx_data = data.get("transaction") if isinstance(data.get("transaction"), dict) else {}
    order_data = data.get("order") if isinstance(data.get("order"), dict) else {}
    tx_status = str(tx_data.get("status") or "").strip().upper()
    raw_amount = order_data.get("amount")
    if raw_amount is None:
        raw_amount = tx_data.get("amount")
    if raw_amount is None:
        raw_amount = order.amount_idr

    try:
        amount = Decimal(str(raw_amount))
    except Exception as exc:
        raise DokuError("DOKU Check Status returned invalid amount") from exc

    if tx_status in ("SUCCESS", "FAILED", "EXPIRED"):
        return settle_webhook_notification(
            invoice_number=order.invoice_number,
            amount=amount,
            tx_status=tx_status,
            payload=data,
        )

    return 200, {"status": "pending", "doku_status": tx_status or "PENDING"}


def settle_webhook_notification(
    invoice_number: str,
    amount: Decimal,
    tx_status: str,
    payload: dict,
) -> tuple[int, dict]:
    """Atomically lock the order and idempotently settle credits or subscription expiry."""
    normalized_status = tx_status.strip().upper()

    with transaction.atomic():
        try:
            order = PaymentOrder.objects.select_for_update().get(
                invoice_number=invoice_number
            )
        except PaymentOrder.DoesNotExist:
            return 404, {"error": "Order not found"}

        if amount != Decimal(order.amount_idr):
            return 400, {"error": "Amount mismatch"}

        if order.status == PaymentOrder.Status.PAID:
            return 200, {"status": "already_paid"}

        if normalized_status in (PaymentOrder.Status.FAILED, PaymentOrder.Status.EXPIRED):
            order.status = normalized_status
            order.raw_webhook_payload = payload
            order.save(update_fields=["status", "raw_webhook_payload"])
            return 200, {"status": normalized_status.lower()}

        if normalized_status != "SUCCESS":
            return 200, {"status": "ignored"}

        package = PACKAGES.get(order.package_code)
        if package is None:
            return 400, {"error": "Unsupported package code"}

        if order.user_id is None:
            order.status = PaymentOrder.Status.PAID
            order.paid_at = timezone.now()
            order.raw_webhook_payload = payload
            order.save(update_fields=["status", "paid_at", "raw_webhook_payload"])
            return 200, {"status": "paid_account_deleted"}

        user_model = get_user_model()
        user = user_model.objects.select_for_update().get(pk=order.user_id)
        now = timezone.now()

        if package["credits"] > 0:
            credits = int(package["credits"])
            user.credit_balance += credits
            user.save(update_fields=["credit_balance"])
            CreditLedger.objects.create(
                user=user,
                delta=credits,
                reason=CreditLedger.Reason.PURCHASE,
                order=order,
            )
        elif package["duration_days"] > 0:
            duration_days = int(package["duration_days"])
            current_expiry = user.subscription_expires_at
            base_time = max(now, current_expiry) if current_expiry is not None else now
            user.subscription_plan = order.package_code
            user.subscription_expires_at = base_time + timedelta(days=duration_days)
            user.save(update_fields=["subscription_plan", "subscription_expires_at"])
        else:
            return 400, {"error": "Invalid package configuration"}

        order.status = PaymentOrder.Status.PAID
        order.paid_at = now
        order.raw_webhook_payload = payload
        order.save(update_fields=["status", "paid_at", "raw_webhook_payload"])
        return 200, {"status": "paid"}

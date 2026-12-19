import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from billing.constants import PAYMENT_DUE_MINUTES, PAYMENT_EXPIRE_GRACE_MINUTES
from billing.doku import check_order_status
from billing.models import PaymentOrder

logger = logging.getLogger(__name__)


@shared_task
def expire_pending_orders(
    due_minutes: int = PAYMENT_DUE_MINUTES + PAYMENT_EXPIRE_GRACE_MINUTES,
) -> int:
    """Reconcile stale PENDING orders via DOKU Check Status (when configured) before marking EXPIRED."""
    cutoff = timezone.now() - timedelta(minutes=due_minutes)
    stale_orders = list(
        PaymentOrder.objects.filter(
            status=PaymentOrder.Status.PENDING,
            created_at__lt=cutoff,
        )
    )
    if not stale_orders:
        return 0

    reconcile_enabled = bool(settings.DOKU_CLIENT_ID and settings.DOKU_SECRET_KEY)
    to_expire_ids = []
    for order in stale_orders:
        if reconcile_enabled:
            try:
                status_code, body = check_order_status(order)
                if status_code == 200 and body.get("status") in ("paid", "already_paid", "failed", "expired"):
                    continue
            except Exception as exc:
                logger.warning("DOKU status reconciliation failed for %s: %s", order.invoice_number, exc)
        to_expire_ids.append(order.id)

    if not to_expire_ids:
        return 0
    return PaymentOrder.objects.filter(
        id__in=to_expire_ids,
        status=PaymentOrder.Status.PENDING,
    ).update(status=PaymentOrder.Status.EXPIRED)

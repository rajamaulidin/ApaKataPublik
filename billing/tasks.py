from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from billing.constants import PAYMENT_DUE_MINUTES, PAYMENT_EXPIRE_GRACE_MINUTES
from billing.models import PaymentOrder


@shared_task
def expire_pending_orders(
    due_minutes: int = PAYMENT_DUE_MINUTES + PAYMENT_EXPIRE_GRACE_MINUTES,
) -> int:
    """Mark abandoned PENDING payment orders as EXPIRED after payment window + grace buffer."""
    cutoff = timezone.now() - timedelta(minutes=due_minutes)
    return PaymentOrder.objects.filter(
        status=PaymentOrder.Status.PENDING,
        created_at__lt=cutoff,
    ).update(status=PaymentOrder.Status.EXPIRED)

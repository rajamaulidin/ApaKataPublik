import uuid

from django.conf import settings
from django.db import models


class PaymentOrder(models.Model):
    """Tracks QRIS checkout orders and settlement state for credits or subscriptions."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PAID = "PAID", "Paid"
        EXPIRED = "EXPIRED", "Expired"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="payment_orders",
    )
    invoice_number = models.CharField(max_length=100, unique=True)
    package_code = models.CharField(max_length=20)
    amount_idr = models.PositiveIntegerField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    payment_url = models.URLField(max_length=500, blank=True, default="")
    raw_webhook_payload = models.JSONField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.invoice_number} ({self.package_code} - {self.status})"


class CreditLedger(models.Model):
    """Immutable audit log of credit purchases, job consumptions, and idempotent refunds."""

    class Reason(models.TextChoices):
        PURCHASE = "PURCHASE", "Purchase"
        CONSUME = "CONSUME", "Consume"
        REFUND = "REFUND", "Refund"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="credit_ledger",
    )
    delta = models.IntegerField()
    reason = models.CharField(max_length=20, choices=Reason.choices)
    order = models.ForeignKey(
        PaymentOrder,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ledger_entries",
    )
    job_id = models.UUIDField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["job_id", "reason"],
                condition=models.Q(reason="REFUND", job_id__isnull=False),
                name="unique_refund_per_job",
            )
        ]

    def __str__(self) -> str:
        return f"{self.user_id}: {self.reason} ({self.delta:+d})"

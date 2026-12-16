from django.contrib import admin

from billing.models import CreditLedger, PaymentOrder


@admin.register(PaymentOrder)
class PaymentOrderAdmin(admin.ModelAdmin):
    """Admin configuration for QRIS checkout payment orders."""

    list_display = (
        "invoice_number",
        "user",
        "package_code",
        "amount_idr",
        "status",
        "paid_at",
        "created_at",
    )
    list_filter = ("status", "package_code")
    search_fields = ("invoice_number", "user__email", "user__username")
    readonly_fields = ("id", "created_at")


@admin.register(CreditLedger)
class CreditLedgerAdmin(admin.ModelAdmin):
    """Admin configuration for credit consumption, purchase, and refund ledger entries."""

    list_display = ("id", "user", "reason", "delta", "order", "job_id", "created_at")
    list_filter = ("reason",)
    search_fields = ("user__email", "user__username", "job_id", "order__invoice_number")
    readonly_fields = ("created_at",)

from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from billing.doku import settle_webhook_notification
from billing.models import PaymentOrder


class Command(BaseCommand):
    """Simulate a DOKU QRIS payment webhook locally when DEBUG=True."""

    help = "Simulate payment webhook settlement for a PaymentOrder (DEBUG=True only)."

    def add_arguments(self, parser):
        parser.add_argument("invoice_number", type=str, help="Invoice number of the PaymentOrder.")
        parser.add_argument(
            "--status",
            type=str,
            default="SUCCESS",
            choices=["SUCCESS", "FAILED", "EXPIRED"],
            help="Simulated transaction status (default: SUCCESS).",
        )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("simulate_doku_webhook refuses to run unless DEBUG is True.")

        invoice_number = options["invoice_number"]
        tx_status = options["status"]

        try:
            order = PaymentOrder.objects.get(invoice_number=invoice_number)
        except PaymentOrder.DoesNotExist as exc:
            raise CommandError(f"PaymentOrder not found: {invoice_number}") from exc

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
        status_code, body = settle_webhook_notification(
            invoice_number=order.invoice_number,
            amount=Decimal(order.amount_idr),
            tx_status=tx_status,
            payload=payload,
        )
        if status_code != 200:
            raise CommandError(f"Failed to settle {invoice_number}: {body}")

        self.stdout.write(self.style.SUCCESS(f"{invoice_number}: {body['status']}"))

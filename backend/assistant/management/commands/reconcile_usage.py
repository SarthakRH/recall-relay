"""Offline operator reconciliation. Never fetches usage or reads provider credentials."""

from decimal import Decimal, InvalidOperation
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from assistant.controls import reconcile_usage


class Command(BaseCommand):
    help = "Apply one authoritative usage receipt to an internal request; no network calls."

    def add_arguments(self, parser):
        parser.add_argument("--request-id", required=True, type=UUID)
        parser.add_argument("--receipt-id", required=True)
        parser.add_argument("--cost-usd", required=True)
        parser.add_argument("--generation-id", default="")

    def handle(self, *args, **options):
        try:
            cost = Decimal(options["cost_usd"])
            if not cost.is_finite() or cost < 0:
                raise ValueError
        except (InvalidOperation, ValueError):
            raise CommandError("Cost must be a finite nonnegative Decimal.") from None
        try:
            request = reconcile_usage(
                options["request_id"],
                receipt_id=options["receipt_id"],
                cost=cost,
                generation_id=options["generation_id"],
            )
        except Exception:
            # Do not print upstream receipt content, prompts, keys or DB exception parameters.
            raise CommandError(
                "Receipt rejected; check request identity and authoritative accounting."
            ) from None
        self.stdout.write(f"{request.pk}: {request.state}; cost_usd={request.cost_usd}")

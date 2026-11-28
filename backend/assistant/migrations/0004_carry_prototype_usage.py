"""Carry prototype spend into the same hierarchy without treating a historic cap as credit."""
from datetime import UTC, timedelta
from decimal import Decimal

from django.conf import settings
from django.db import migrations


def carry_forward(apps, schema_editor):
    Run = apps.get_model('assistant', 'AssistantRun')
    Request = apps.get_model('assistant', 'AIRequest')
    Ledger = apps.get_model('assistant', 'SpendLedger')
    Route = apps.get_model('assistant', 'RouteControl')
    totals_spent = Decimal(0)
    totals_reserved = Decimal(0)
    inconsistent = False
    for run in Run.objects.order_by('created_at', 'id').iterator():
        when = run.created_at.astimezone(UTC)
        cost = run.cost_usd
        if cost is not None and cost > run.reserved_usd:
            inconsistent = True
        # A crashed prototype RESERVED row is uncertain, never a fresh transport slot.
        unknown = cost is None
        request = Request.objects.create(
            run_id=run.pk, attempt=1, model=run.model, price_version='legacy-prototype-unverified',
            input_token_bound=run.input_token_bound, reserved_usd=run.reserved_usd,
            cost_usd=cost, state='unknown' if unknown else 'settled',
            overrun_usd=max(Decimal(0), cost - run.reserved_usd) if cost is not None else Decimal(0),
            generation_id=run.generation_id if not Request.objects.filter(
                generation_id=run.generation_id).exclude(generation_id='').exists() else '',
            settled_at=run.completed_at if not unknown else None,
            created_at=run.created_at,
        )
        specs = [
            (f'system:{when:%Y-%m}', 0, settings.AI_MONTHLY_SYSTEM_LIMIT_USD),
            (f'tenant:{run.tenant_id}:{when:%Y-%m}', 1, settings.AI_MONTHLY_TENANT_LIMIT_USD),
            (f'user:{run.actor_id}:{when:%Y-%m-%d}', 2, settings.AI_DAILY_USER_LIMIT_USD),
            (f'run:{run.pk}', 3, settings.AI_RUN_LIMIT_USD),
        ]
        for name, rank, cap in specs:
            row, _ = Ledger.objects.get_or_create(name=name, defaults={'rank': rank, 'limit_usd': cap})
            if unknown:
                row.reserved_usd += run.reserved_usd
            else:
                row.spent_usd += cost
            row.blocked = row.spent_usd + row.reserved_usd > Decimal(str(cap))
            row.save()
            request.ledgers.add(row)
        if unknown:
            totals_reserved += run.reserved_usd
        else:
            totals_spent += cost
        if run.case.tenant_id != run.tenant_id:
            inconsistent = True
        run.attempts = 1
        run.deadline_at = run.created_at + timedelta(seconds=180)
        if unknown:
            run.status = 'cost_unknown'
        run.save()
    legacy = Ledger.objects.filter(name='prototype').first()
    if (not legacy and (totals_spent or totals_reserved)) or (
        legacy and (legacy.spent_usd != totals_spent or legacy.reserved_usd != totals_reserved)
    ):
        inconsistent = True
    if inconsistent:
        Route.objects.update_or_create(model='__system__', defaults={'disabled': True})
    # The old row is retained as a frozen historic snapshot. New controls never write it.


class Migration(migrations.Migration):
    dependencies = [('assistant', '0003_request_controls')]
    operations = [migrations.RunPython(carry_forward, reverse_code=None)]

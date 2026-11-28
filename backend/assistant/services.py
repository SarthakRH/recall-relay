"""Read-only case explanation (ADR-0003, proposed; master guide §8.4-8.5, §9.4 shared controls).

Flow: check the flag and demo scope → build the bounded context → reserve the worst-case
cost under a row lock → send one request with no transaction open → validate → settle.
Nothing here calls a workflow service or writes case, proposal, hold, acknowledgement or
audit rows. The writes are confined to the assistant app.
"""

import json
from decimal import Decimal

from django.conf import settings
from rest_framework.exceptions import ValidationError

from accounts.models import Tenant
from assistant.client import PRICE_CEILINGS, build_payload
from assistant.context import MAX_QUESTION_CHARS, ContextTooLarge, build_context
from assistant.controls import (
    AssistantBudgetExceeded as AssistantBudgetExceeded,
)
from assistant.controls import (
    AssistantUnavailable as AssistantUnavailable,
)
from assistant.controls import (
    create_run,
    execute_request,
    record_result,
    settle_request,
)
from assistant.controls import (
    reserve_amount as reserve_amount,
)
from assistant.models import AssistantRun
from assistant.validation import ANSWER_SCHEMA, validate_answer
from cases.models import Case
from common.scoping import TenantContext, get_scoped_or_404

# The response schema travels with the request, so it counts against the input bound.
SCHEMA_TOKENS = len(json.dumps(ANSWER_SCHEMA).encode("utf-8"))


def _check_available(ctx: TenantContext) -> str:
    if not settings.AI_ENABLED:
        raise AssistantUnavailable("The assistant is turned off.", code="ai_disabled")
    if settings.APP_MODE != "demo" or ctx.tenant.mode != Tenant.Mode.DEMO:
        raise AssistantUnavailable(
            "The assistant prototype runs only on synthetic demo workspaces.", code="ai_demo_only"
        )
    model = settings.AI_ASSISTANT_MODEL
    if model not in PRICE_CEILINGS:
        raise AssistantUnavailable(
            "The configured model is not on the allowlist.", code="ai_model_not_allowed"
        )
    return model


def reserve_run(ctx: TenantContext, case: Case, question: str, context, model: str) -> AssistantRun:
    return create_run(ctx, case, question, context, model)


def _settle(run_id, *, status_value: str, cost: Decimal | None, **fields) -> AssistantRun:
    # Compatibility wrapper: the prototype has exactly one request.
    run = AssistantRun.objects.get(pk=run_id)
    request = run.requests.get(attempt=1)
    if request.state == "settled":
        return run
    metadata = {
        k: fields.pop(k)
        for k in ("generation_id", "error_code", "actual_model", "provider", "usage", "latency_ms")
        if k in fields
    }
    settle_request(request.pk, status_value=status_value, cost=cost, fields=fields, **metadata)
    run.refresh_from_db()
    return run


def _uuids(source_ids) -> list[str]:
    return sorted(s.removeprefix("evidence:") for s in source_ids)[:20]


def explain_case(ctx: TenantContext, case_id, question: str, *, client) -> dict:
    model = _check_available(ctx)
    question = (question or "").strip()
    if not question or len(question) > MAX_QUESTION_CHARS:
        raise ValidationError({"question": f"Ask a question of 1 to {MAX_QUESTION_CHARS} characters."})
    case = get_scoped_or_404(
        Case.objects.select_related(
            "last_candidate", "last_screened_recall_revision", "last_screened_inventory_revision"
        ),
        ctx,
        case_id,
    )
    try:
        context = build_context(case, question, schema_tokens=SCHEMA_TOKENS)
    except ContextTooLarge as exc:
        raise AssistantUnavailable(str(exc), code="ai_context_too_large") from None
    payload = build_payload(context.messages, ANSWER_SCHEMA, model=model)
    run = reserve_run(ctx, case, question, context, model)
    request = run.requests.get(attempt=1)
    response = execute_request(ctx, request.pk, payload=payload, client=client)

    result = validate_answer(
        response.content,
        context.sources,
        present_fields=context.present_fields,
        omitted_ids=context.omitted_evidence_ids,
        omitted_count=context.omitted_evidence,
        sent_evidence_ids=context.sent_evidence_ids,
    )
    final_status = AssistantRun.Status.ANSWERED if result.ok else AssistantRun.Status.ABSTAINED
    run = record_result(
        request.pk,
        status_value=final_status,
        answer=result.answer,
        validation_errors=result.messages,
        diagnostics={**result.diagnostics, "uncited_evidence": result.uncited_evidence}
        if result.diagnostics
        else {},
        prompt_tokens=response.prompt_tokens,
        completion_tokens=response.completion_tokens,
    )
    return {
        "run_id": str(run.id),
        "status": "answered" if result.ok else "abstained",
        "answer": result.answer,
        "case_version": context.case_version,
        "omitted_evidence": context.omitted_evidence,
        # Server-generated evidence accounting (IDs are case evidence UUIDs, capped at 20 each).
        "evidence": {
            "sent": _uuids(context.sent_evidence_ids),
            "uncited": _uuids(result.uncited_evidence),
            "omitted": _uuids(context.omitted_evidence_ids),
        },
        "cost_usd": None if run.cost_usd is None else str(run.cost_usd),
        "read_only": True,
        "prototype": True,
    }

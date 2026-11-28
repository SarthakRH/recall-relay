"""Fixed Case Assistant tool registry (master guide §8.2, T12).

The model chooses only a tool name from this dictionary and that tool's arguments. Actor,
tenant, case, run, permissions, revision snapshot and deadline come from `ToolContext`, which
the server builds; they are never model arguments. Arguments are validated with JSON Schema
(unknown keys rejected) and again by each tool against the case scope.

Tools read scoped evidence and create reviewable `AssistantDraft` rows only. None approves,
acknowledges, assigns, notifies, emails, fetches URLs, runs code or touches proposals, tasks or
holds. Photo evidence is described by its operator caption and hashes; image bytes are never
read here.
"""

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from django.conf import settings
from jsonschema import Draft202012Validator

from accounts.models import Membership, Role
from assistant.context import _plain, _stock_source, comparison_facts
from assistant.models import AgentStep, AssistantDraft
from cases.models import Case, Evidence, EvidenceTask, Hold, Proposal
from common.scoping import TenantContext
from recalls.extraction import extract_date_code_scope
from recalls.matching import evaluate
from recalls.models import FeedState, RecallRevision
from recalls.selectors import notice_facts

MAX_TOOL_EXECUTIONS = 6
MAX_TOOLS_PER_RESPONSE = 2
MAX_RESULT_BYTES = 1400
MAX_CONTEXT_BYTES = 2400
SPAN_CHARS = 200
MAX_SPANS_PER_EVIDENCE = 3
# Final-only runs (no tool route): one server read of stored text evidence, same cap as one
# read_evidence call, sized to fit the final call's input bound beside the case context.
MAX_SERVER_EVIDENCE = 5
MAX_SERVER_EVIDENCE_BYTES = 2800
MISSING_FIELDS = ["brand", "model", "serial", "date_code", "upc", "label_photo"]
# Draft evidence-request fields are the T05 task fields; the model cannot invent others.
REQUEST_FIELDS = sorted(EvidenceTask.Field.values)


def _obj(properties: dict, required: list[str]) -> dict:
    return {"type": "object", "additionalProperties": False, "properties": properties, "required": required}


_UUID = {"type": "string", "minLength": 36, "maxLength": 36}

# Model-facing schemas stay simple; local checks below are stricter (§8.3).
SCHEMAS = {
    "get_case_context": _obj({}, []),
    "search_recall_candidates": _obj(
        {
            "query": {"type": "string", "minLength": 2, "maxLength": 100},
            "limit": {"type": "integer", "minimum": 1, "maximum": 10},
        },
        ["query", "limit"],
    ),
    "read_evidence": _obj(
        {
            "evidence_ids": {
                "type": "array",
                "items": _UUID,
                "minItems": 1,
                "maxItems": 5,
                "uniqueItems": True,
            }
        },
        ["evidence_ids"],
    ),
    "compare_identifiers": _obj({"recall_revision_id": _UUID}, ["recall_revision_id"]),
    "draft_evidence_request": _obj(
        {
            "missing_fields": {
                "type": "array",
                "items": {"type": "string", "enum": REQUEST_FIELDS},
                "minItems": 1,
                "maxItems": 6,
                "uniqueItems": True,
            },
            "question": {"type": "string", "minLength": 5, "maxLength": 500},
            "member_id": _UUID,
        },
        ["missing_fields", "question", "member_id"],
    ),
    "draft_application_hold": _obj(
        {
            "recall_revision_id": _UUID,
            "justification": {"type": "string", "minLength": 5, "maxLength": 1000},
            "evidence_ids": {
                "type": "array",
                "items": _UUID,
                "minItems": 1,
                "maxItems": 5,
                "uniqueItems": True,
            },
        },
        ["recall_revision_id", "justification", "evidence_ids"],
    ),
    "handoff_to_reviewer": _obj(
        {
            "reason": {"type": "string", "minLength": 5, "maxLength": 500},
            "missing_fields": {
                "type": "array",
                "items": {"type": "string", "enum": MISSING_FIELDS},
                "maxItems": 6,
                "uniqueItems": True,
            },
        },
        ["reason", "missing_fields"],
    ),
}

DESCRIPTIONS = {
    "get_case_context": "Reload this case's context.",
    "search_recall_candidates": "Search stored public notices.",
    "read_evidence": "Read spans of this case's evidence.",
    "compare_identifiers": "Compare stock with a notice revision.",
    "draft_evidence_request": "Draft an evidence request (draft only).",
    "draft_application_hold": "Draft an internal hold (draft only).",
    "handoff_to_reviewer": "Hand off to a human reviewer.",
}
# Model-facing schemas stay simple (§8.3); the stricter bounds above are enforced locally.
_LOCAL_ONLY = {"minLength", "maxLength", "minimum", "maximum", "minItems", "maxItems", "uniqueItems"}


def _model_schema(schema):
    if isinstance(schema, dict):
        return {k: _model_schema(v) for k, v in schema.items() if k not in _LOCAL_ONLY}
    return schema


TOOL_NAMES = tuple(SCHEMAS)
_VALIDATORS = {name: Draft202012Validator(schema) for name, schema in SCHEMAS.items()}


def tool_definition(name: str) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": DESCRIPTIONS[name],
            "parameters": _model_schema(SCHEMAS[name]),
        },
    }


# Tools a role may use. Every tool also rechecks inside its own service code.
_ROLE_TOOLS = {
    "read": ("get_case_context", "search_recall_candidates", "read_evidence", "compare_identifiers"),
    "request": ("draft_evidence_request", "handoff_to_reviewer"),
    "hold": ("draft_application_hold",),
}


# Fixed ceiling while the read-only trial mode (settings.AI_TOOL_TRIAL_MODE) is active. A code constant,
# never configuration, so a missing or invalid setting cannot widen it.
TRIAL_READ_TOOLS = frozenset(_ROLE_TOOLS["read"])


def trial_mode_blocks(name: str) -> bool:
    """True when trial mode is active and `name` is outside the fixed read-only set."""
    return bool(settings.AI_TOOL_TRIAL_MODE) and name not in TRIAL_READ_TOOLS


def permitted_tools(membership: Membership) -> list[str]:
    allowed = set(_ROLE_TOOLS["read"])
    if membership.has_role(Role.OPERATOR) or membership.has_role(Role.REVIEWER):
        allowed |= set(_ROLE_TOOLS["request"])
    if membership.has_role(Role.REVIEWER):
        allowed |= set(_ROLE_TOOLS["hold"])
    return [name for name in TOOL_NAMES if name in allowed and not trial_mode_blocks(name)]


def definitions_for(names) -> list[dict]:
    return [tool_definition(name) for name in names]


def definitions_valid(tools) -> bool:
    """The transport policy accepts only an ordered, duplicate-free subset of this exact registry."""
    if not isinstance(tools, list) or not tools:
        return False
    names = []
    for tool in tools:
        name = tool.get("function", {}).get("name") if isinstance(tool, dict) else None
        if name not in SCHEMAS or tool != tool_definition(name):
            return False
        names.append(name)
    return len(set(names)) == len(names) and names == [n for n in TOOL_NAMES if n in names]


@dataclass
class ToolContext:
    """Server-injected; never model-selectable."""

    tenant_ctx: TenantContext
    case_id: uuid.UUID
    run_id: uuid.UUID
    snapshot: dict
    deadline_at: datetime
    permitted: list[str]
    compared_revisions: set[str] = field(default_factory=set)
    read_spans: dict[str, dict] = field(default_factory=dict)


class ToolRejected(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def parse_arguments(name: str, raw: str, permitted) -> dict:
    if name not in SCHEMAS:
        raise ToolRejected("unknown_tool")
    if name not in permitted or trial_mode_blocks(name):  # Re-checked at execution, not only when listing.
        raise ToolRejected("tool_not_permitted")
    try:
        arguments = json.loads(raw or "{}")
    except (TypeError, ValueError):
        raise ToolRejected("invalid_arguments_json") from None
    if not isinstance(arguments, dict) or not _VALIDATORS[name].is_valid(arguments):
        raise ToolRejected("invalid_arguments")
    for key in ("evidence_ids", "recall_revision_id", "member_id"):
        values = arguments.get(key)
        for value in values if isinstance(values, list) else [values] if values else []:
            try:
                uuid.UUID(value)
            except ValueError:
                raise ToolRejected("invalid_reference") from None
    return arguments


# --- shared helpers -----------------------------------------------------------------------------------


def _case(tool: ToolContext, *, lock=False) -> Case:
    queryset = Case.objects.select_related(
        "inventory_item",
        "recall",
        "last_candidate",
        "last_screened_recall_revision",
        "last_screened_inventory_revision",
    )
    if lock:
        queryset = Case.objects.select_for_update()
    return queryset.get(pk=tool.case_id, tenant_id=tool.tenant_ctx.tenant.id)


def feed_fresh(now) -> bool:
    """§7.7: older than 12 hours (or never fetched) disables automated action-ready drafts."""
    from recalls.feed import SOURCE
    from recalls.feed_status import retrieval_state

    state = FeedState.objects.filter(source=SOURCE).first()
    return retrieval_state(state.last_success_at if state else None, now) in ("fresh", "warning")


def spans_for(evidence: Evidence) -> list[dict]:
    """Deterministic immutable spans: the evidence row and its hash never change."""
    text = evidence.text or ""
    return [
        {"span_id": f"s{n}", "text": text[start : start + SPAN_CHARS]}
        for n, start in enumerate(range(0, len(text), SPAN_CHARS), start=1)
    ]


def _case_evidence(case: Case, ids) -> list[Evidence]:
    found = {str(e.id): e for e in Evidence.objects.filter(case=case, tenant_id=case.tenant_id, id__in=ids)}
    if len(found) != len(set(ids)):
        raise ToolRejected("evidence_not_in_case")
    return [found[i] for i in ids]


def _case_revision(case: Case, revision_id: str) -> RecallRevision:
    revision = RecallRevision.objects.filter(pk=revision_id, recall_id=case.recall_id).first()
    if revision is None:
        raise ToolRejected("revision_not_in_case_scope")
    return revision


# --- tools -------------------------------------------------------------------------------------------


def assessment_match_block(tool: ToolContext) -> str:
    """Use the screened records to identify unresolved evidence before the final answer."""
    case = _case(tool)
    if case.last_candidate.kind == "conflicting":
        return "identifier_conflict"
    stock = case.last_screened_inventory_revision
    notice = case.last_screened_recall_revision
    if not (stock.date_code_raw or "").strip() and extract_date_code_scope(notice.description):
        return "date_code_unrecorded"
    return ""


def get_case_context(tool: ToolContext, _args) -> dict:
    case = _case(tool)
    notice = case.last_screened_recall_revision
    evidence = [
        {
            "evidence_id": str(e.id),
            "kind": e.kind,
            "origin": e.origin,
            "chars": len(e.text or ""),
            **(
                {"note": "photo: operator caption only; the image is not available"}
                if e.kind == "photo"
                else {}
            ),
        }
        for e in case.evidence.order_by("created_at", "id")[:8]
    ]
    return {
        "case_id": str(case.id),
        "case_version": case.version,
        "case_status": case.status,
        "candidate_kind": case.last_candidate.kind,
        "stock": _stock_source(case.last_screened_inventory_revision),
        "notice": {
            "recall_revision_id": str(notice.id),
            "recall_number": case.recall.recall_number,
            "title": _plain(notice.title)[:200],
        },
        "comparison_facts": comparison_facts(case)[:6],
        "evidence": evidence,
        "stale": tool.snapshot.get("stale", False),
    }


def search_recall_candidates(tool: ToolContext, args) -> dict:
    from django.db.models import Q

    from recalls.models import Recall

    query = _plain(args["query"])[:100]
    current = Recall.objects.values("current_revision")
    revisions = (
        RecallRevision.objects.filter(pk__in=current)
        .filter(Q(title__icontains=query) | Q(identifiers__value_raw__icontains=query))
        .select_related("recall")
        .distinct()
        .order_by("recall__recall_number")[: args["limit"]]
    )
    return {
        "query": query,
        "source": "locally stored public notices; coverage limited to fetched windows",
        "results": [
            {
                "recall_revision_id": str(r.id),
                "recall_number": r.recall.recall_number,
                "title": _plain(r.title)[:120],
                "in_this_case": r.recall_id == _case(tool).recall_id,
                "match_reason": "title or listed identifier contains the query",
            }
            for r in revisions
        ],
    }


def read_evidence(tool: ToolContext, args) -> dict:
    case = _case(tool)
    items = []
    for evidence in _case_evidence(case, args["evidence_ids"]):
        spans = spans_for(evidence)
        shown = spans[:MAX_SPANS_PER_EVIDENCE]
        for span in shown:
            tool.read_spans[f"{evidence.id}:{span['span_id']}"] = span
        items.append(
            {
                "evidence_id": str(evidence.id),
                "sha256": evidence.content_sha256,
                "kind": evidence.kind,
                "origin": evidence.origin,
                "verification_status": evidence.verification_status,
                "spans": shown,
                "omitted_spans": len(spans) - len(shown),
            }
        )
    return {"untrusted_evidence": items}


def server_evidence_read(tool: ToolContext) -> dict:
    """The final-only run's evidence, read by the server through `read_evidence` (same ids and spans).

    Only this case's text evidence in this tenant is read. Photo evidence is counted, never read: its
    caption is not a transcription of the image. Items that do not fit are dropped whole and
    counted, never cut, so every span shown is a complete stored span.
    """
    evidence = list(_case(tool).evidence.order_by("created_at", "id"))
    eligible = [e for e in evidence if e.kind != "photo" and (e.text or "").strip()]
    chosen = [str(e.id) for e in eligible[:MAX_SERVER_EVIDENCE]]
    items = read_evidence(tool, {"evidence_ids": chosen})["untrusted_evidence"] if chosen else []
    result = {"untrusted_evidence": items}
    while items and len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > MAX_SERVER_EVIDENCE_BYTES:
        items.pop()
    shown = {item["evidence_id"] for item in items}
    tool.read_spans = {key: span for key, span in tool.read_spans.items() if key.split(":")[0] in shown}
    result["not_read"] = {
        "photo": sum(e.kind == "photo" for e in evidence),
        "empty": sum(e.kind != "photo" and not (e.text or "").strip() for e in evidence),
        "over_limit": len(eligible) - len(items),
    }
    return result


def compare_identifiers(tool: ToolContext, args) -> dict:
    case = _case(tool)
    revision = _case_revision(case, args["recall_revision_id"])
    from cases.services import _facts

    stock = case.inventory_item.current_revision
    result = evaluate(_facts(stock), notice_facts(revision))
    reasons = result.reasons()
    tool.compared_revisions.add(str(revision.id))
    return {
        "recall_revision_id": str(revision.id),
        "inventory_revision_id": str(stock.id),
        "kind": result.kind,
        "is_candidate": result.is_candidate,
        "agreements": [_plain(e.get("field")) for e in reasons.get("matched") or []],
        "conflicts": [_plain(e.get("field")) for e in reasons.get("disagreeing") or []],
        "partial": [_plain(e.get("field")) for e in reasons.get("partial") or []],
        "missing": [_plain(e.get("field")) for e in reasons.get("missing") or []],
        "is_screened_revision": revision.id == case.last_screened_recall_revision_id,
        "is_current_revision": revision.id == case.recall.current_revision_id,
    }


def _active_operator(tool: ToolContext, member_id: str) -> Membership:
    membership = Membership.objects.filter(
        tenant_id=tool.tenant_ctx.tenant.id, user_id=member_id, revoked_at__isnull=True, user__is_active=True
    ).first()
    if membership is None or not membership.has_role(Role.OPERATOR):
        raise ToolRejected("assignee_not_tenant_operator")
    return membership


def _draft(tool: ToolContext, case: Case, call_id: str, kind: str, payload: dict, action_ready=False):
    draft, _ = AssistantDraft.objects.get_or_create(
        run_id=tool.run_id,
        tool_call_id=call_id,
        defaults={
            "tenant_id": tool.tenant_ctx.tenant.id,
            "case": case,
            "kind": kind,
            "payload": payload,
            "action_ready": action_ready,
            "case_version": case.version,
            "created_by": tool.tenant_ctx.user,
        },
    )
    return {
        "draft_id": str(draft.id),
        "kind": draft.kind,
        "status": draft.status,
        "action_ready": draft.action_ready,
    }


def draft_evidence_request(tool: ToolContext, args, call_id: str) -> dict:
    case = _case(tool, lock=True)
    if case.status == Case.Status.RESOLVED:
        raise ToolRejected("case_resolved")
    member = _active_operator(tool, args["member_id"])
    payload = {
        "question": args["question"].strip(),
        "requested_fields": sorted(args["missing_fields"]),
        "assignee_id": str(member.user_id),
    }
    return _draft(tool, case, call_id, AssistantDraft.Kind.EVIDENCE_REQUEST, payload)


def draft_application_hold(tool: ToolContext, args, call_id: str) -> dict:
    from django.utils import timezone

    case = _case(tool, lock=True)
    if case.status == Case.Status.RESOLVED:
        raise ToolRejected("case_resolved")
    revision = _case_revision(case, args["recall_revision_id"])
    if (
        revision.id != case.recall.current_revision_id
        or revision.id != case.last_screened_recall_revision_id
        or case.inventory_item.current_revision_id != case.last_screened_inventory_revision_id
    ):
        raise ToolRejected("source_changed_rescreen_first")
    if str(revision.id) not in tool.compared_revisions:
        raise ToolRejected("comparison_required")
    if (
        Hold.objects.filter(case=case).exists()
        or Proposal.objects.filter(case=case, status=Proposal.Status.PENDING_REVIEW).exists()
    ):
        raise ToolRejected("hold_or_proposal_exists")
    evidence = _case_evidence(case, args["evidence_ids"])
    from cases.services import _facts

    result = evaluate(_facts(case.inventory_item.current_revision), notice_facts(revision))
    payload = {
        "recall_revision_id": str(revision.id),
        "inventory_revision_id": str(case.inventory_item.current_revision_id),
        "justification": args["justification"].strip(),
        "evidence_ids": [str(e.id) for e in evidence],
        "comparison": {"kind": result.kind, "is_candidate": result.is_candidate},
    }
    # Quantity and assignee stay human choices in the existing T05 draft-hold form.
    ready = feed_fresh(timezone.now()) and not tool.snapshot.get("stale", False)
    return _draft(tool, case, call_id, AssistantDraft.Kind.INTERNAL_HOLD, payload, action_ready=ready)


def handoff_to_reviewer(tool: ToolContext, args, call_id: str) -> dict:
    case = _case(tool, lock=True)
    payload = {"reason": args["reason"].strip(), "missing_fields": sorted(args["missing_fields"])}
    return _draft(tool, case, call_id, AssistantDraft.Kind.REVIEWER_HANDOFF, payload)


READ_TOOLS = {
    "get_case_context": get_case_context,
    "search_recall_candidates": search_recall_candidates,
    "read_evidence": read_evidence,
    "compare_identifiers": compare_identifiers,
}
WRITE_TOOLS = {
    "draft_evidence_request": draft_evidence_request,
    "draft_application_hold": draft_application_hold,
    "handoff_to_reviewer": handoff_to_reviewer,
}
assert set(READ_TOOLS) | set(WRITE_TOOLS) == set(SCHEMAS)


def bounded(result: dict, limit: int = MAX_RESULT_BYTES) -> dict:
    """Results are JSON with a hard byte cap; an oversized result is replaced, never cut mid-JSON."""
    if len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > limit:
        return {"error": "result_too_large"}
    return result


def restore_state(tool: ToolContext, steps) -> None:
    """Rebuild run-local facts (compared revisions, spans read) from persisted, validated steps."""
    for step in steps:
        if step.status != "ok" or not isinstance(step.result, dict):
            continue
        if step.kind == "tool" and step.tool_name == "compare_identifiers":
            tool.compared_revisions.add(step.result.get("recall_revision_id", ""))
        if step.tool_name == "read_evidence" and step.kind in ("tool", "system"):  # system: server read.
            for item in step.result.get("untrusted_evidence", []):
                for span in item.get("spans", []):
                    tool.read_spans[f"{item['evidence_id']}:{span['span_id']}"] = span


def existing_tool_step(run_id, call_id) -> AgentStep | None:
    return AgentStep.objects.filter(run_id=run_id, tool_call_id=call_id).first()

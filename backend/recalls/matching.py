"""Deterministic, conservative candidate matching (rule `match-v2`, master guide §6.6).

A result ranks an item for investigation. It never states that stock is safe or unaffected.
The rule favors review over silence: a brand the notice names keeps the item a candidate
even when its model is not among the extracted identifiers, because extraction may be incomplete.

Candidate kinds:
- exact: every model value on the item is listed, and the brand is named in the notice.
- ambiguous: partial (prefix) model agreement, or an exact model without brand evidence.
- conflicting: one item model value is listed and another is not, or the brand disagrees.
- missing_identifiers: the brand is named but the item has no model value to compare.
- unlisted_model: the brand is named but no item model value is among the extracted models.
Otherwise there is no candidate, which is reported with no-match wording, never as clearance.
"""

import re
from dataclasses import dataclass, field

from common.identifiers import normalize_identifier
from recalls.extraction import extract_date_code_scope

RULE_VERSION = "match-v2"
MIN_PARTIAL_LENGTH = 3
NO_MATCH_WORDING = (
    "No candidate found in the screened source set as of {time}. Coverage and identifiers may be incomplete."
)


@dataclass(frozen=True)
class InventoryFacts:
    brand_raw: str | None
    brand_norm: str | None
    model_raw: str | None
    model_norm: str | None
    alternate_model_raw: str | None
    alternate_model_norm: str | None
    upc_raw: str | None
    upc_norm: str | None
    serial_raw: str | None
    date_code_raw: str | None
    lot_code_raw: str | None


@dataclass(frozen=True)
class NoticeIdentifier:
    id: str
    kind: str
    value_raw: str
    value_norm: str
    source_field: str
    span_start: int
    span_end: int
    quote: str
    qualifier: str = ""
    range_wording: bool = False


@dataclass(frozen=True)
class NoticeFacts:
    title: str
    description: str
    product_names: tuple[str, ...]
    identifiers: tuple[NoticeIdentifier, ...]


@dataclass
class MatchResult:
    kind: str | None
    summary: str
    matched: list = field(default_factory=list)
    partial: list = field(default_factory=list)
    disagreeing: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    @property
    def is_candidate(self) -> bool:
        return self.kind is not None

    def reasons(self) -> dict:
        return {
            "rule_version": RULE_VERSION,
            "summary": self.summary,
            "matched": self.matched,
            "partial": self.partial,
            "disagreeing": self.disagreeing,
            "missing": self.missing,
            "notes": self.notes,
        }


def _identifier_ref(identifier: NoticeIdentifier) -> dict:
    ref = {
        "identifier_id": identifier.id,
        "notice_value": identifier.value_raw,
        "source_field": identifier.source_field,
        "span": [identifier.span_start, identifier.span_end],
        "quote": identifier.quote,
    }
    if identifier.qualifier:
        ref["qualifier"] = identifier.qualifier
    return ref


def _brand_mention(brand_norm: str, notice: NoticeFacts) -> dict | None:
    pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(brand_norm)}(?![A-Za-z0-9])", re.IGNORECASE)
    fields = [("Title", notice.title)]
    fields += [(f"Products[{i}].Name", name) for i, name in enumerate(notice.product_names)]
    fields += [("Description", notice.description)]
    for source_field, text in fields:
        found = pattern.search(text or "")
        if found:
            return {
                "source_field": source_field,
                "span": [found.start(), found.end()],
                "quote": found.group(0),
            }
    return None


def evaluate(item: InventoryFacts, notice: NoticeFacts) -> MatchResult:
    listed = [i for i in notice.identifiers if i.kind == "model"]
    listed_upcs = [i for i in notice.identifiers if i.kind == "upc"]
    result = MatchResult(kind=None, summary="")

    # Models: each value on the item is compared separately, keeping its column of origin.
    model_values = [
        ("model", item.model_raw, item.model_norm),
        ("alternate_model", item.alternate_model_raw, item.alternate_model_norm),
    ]
    exact_fields, partial_fields, unlisted_fields = [], [], []
    for field_name, raw, norm in model_values:
        if not norm:
            continue
        exact = [i for i in listed if i.value_norm == norm]
        if exact:
            exact_fields.append(field_name)
            result.matched += [
                {"field": field_name, "inventory_value": raw, **_identifier_ref(i)} for i in exact
            ]
            continue
        prefix = [
            i
            for i in listed
            if len(norm) >= MIN_PARTIAL_LENGTH
            and (i.value_norm.startswith(norm) or norm.startswith(i.value_norm))
        ]
        if prefix:
            partial_fields.append(field_name)
            result.partial += [
                {
                    "field": field_name,
                    "inventory_value": raw,
                    "relation": "inventory value is a prefix of the listed model"
                    if i.value_norm.startswith(norm)
                    else "listed model is a prefix of the inventory value",
                    **_identifier_ref(i),
                }
                for i in prefix
            ]
        else:
            unlisted_fields.append(field_name)
            result.disagreeing.append(
                {
                    "field": field_name,
                    "inventory_value": raw,
                    "explanation": "Not among the model identifiers extracted from this notice.",
                }
            )
    if not any(norm for _, _, norm in model_values):
        result.missing.append({"field": "model", "explanation": "The inventory record has no model value."})

    # Brand: supporting evidence only, located in the notice text.
    brand_ref = None
    if item.brand_norm:
        brand_ref = _brand_mention(item.brand_norm, notice)
        if brand_ref:
            result.matched.append({"field": "brand", "inventory_value": item.brand_raw, **brand_ref})
        else:
            result.disagreeing.append(
                {
                    "field": "brand",
                    "inventory_value": item.brand_raw,
                    "explanation": "Brand not named in the notice title, product name or description.",
                }
            )
    else:
        result.missing.append({"field": "brand", "explanation": "The inventory record has no brand value."})

    # UPC: compared only against UPCs the notice explicitly lists.
    if listed_upcs and item.upc_norm:
        upc_hits = [i for i in listed_upcs if i.value_norm == item.upc_norm]
        if upc_hits:
            result.matched += [
                {"field": "upc", "inventory_value": item.upc_raw, **_identifier_ref(i)} for i in upc_hits
            ]
        else:
            result.disagreeing.append(
                {"field": "upc", "inventory_value": item.upc_raw, "explanation": "Not among the listed UPCs."}
            )
    elif not listed_upcs:
        result.missing.append(
            {
                "field": "upc",
                "explanation": "The notice lists no UPC, so UPC cannot confirm or exclude this item.",
            }
        )
    else:
        result.missing.append({"field": "upc", "explanation": "The inventory record has no UPC value."})

    if any(i.range_wording for i in listed):
        result.notes.append("The notice uses range wording near model numbers. Ranges were not expanded.")
    if any(i.qualifier for i in listed):
        result.notes.append(
            "Some listed models carry a qualifier in the notice text; read the quoted source."
        )

    result.kind, result.summary = _classify(exact_fields, partial_fields, unlisted_fields, item, brand_ref)
    _check_date_scope(item, notice, result)
    return result


def _check_date_scope(item: InventoryFacts, notice: NoticeFacts, result: MatchResult) -> None:
    scope = extract_date_code_scope(notice.description)
    if scope is None:
        result.notes.append("Date code was not compared. No date-code scope was extracted from the notice.")
        return
    if result.kind != "exact":
        result.notes.append(
            "The notice refers to date information. Resolve the model and brand before using it."
        )
        return

    reference = {
        "field": "date_code",
        "source_field": "Description",
        "quote": scope.quote,
        "span": [scope.span_start, scope.span_end],
    }
    raw = normalize_identifier(item.date_code_raw)
    if not scope.allowed or not raw or not re.fullmatch(r"(?=[A-Z0-9]*[0-9])[A-Z0-9]{3,16}", raw):
        result.kind = "ambiguous"
        explanation = (
            "The notice's date condition needs human interpretation."
            if not scope.allowed
            else "The notice lists required date codes; a comparable stock date code was not recorded."
        )
        result.summary = f"Model and brand agree. {explanation}"
        result.missing.append({**reference, "explanation": explanation})
    elif raw not in scope.allowed:
        result.kind = "conflicting"
        result.summary = (
            "Model and brand agree, but the recorded date code differs from the notice's list. Review."
        )
        result.disagreeing.append(
            {
                **reference,
                "inventory_value": item.date_code_raw,
                "notice_value": ", ".join(scope.allowed),
                "explanation": "The recorded date code is outside this notice's stated list.",
            }
        )
    else:
        result.summary = "Model, brand and listed date code agree. Confirm the physical label before action."
        result.matched.append({**reference, "inventory_value": item.date_code_raw, "notice_value": raw})


def _classify(exact_fields, partial_fields, unlisted_fields, item, brand_ref):
    brand_named = brand_ref is not None
    brand_conflict = bool(item.brand_norm) and not brand_named
    has_model_value = bool(exact_fields or partial_fields or unlisted_fields)

    if exact_fields and (unlisted_fields or brand_conflict):
        return (
            "conflicting",
            "One identifier matches a listed model, but another value disagrees. Review the evidence.",
        )
    if partial_fields and unlisted_fields:
        return (
            "conflicting",
            "Model values disagree: one partly matches a listed model and another is not listed.",
        )
    if exact_fields and not partial_fields and brand_named:
        return (
            "exact",
            "Exact listed model and a brand named in the notice. Confirm the physical label before action.",
        )
    if exact_fields or partial_fields:
        return "ambiguous", "Partial agreement only. Obtain the full model number or brand before deciding."
    if not has_model_value and brand_named:
        return (
            "missing_identifiers",
            "Brand is named in the notice, but no model is recorded. Status is unknown.",
        )
    if unlisted_fields and brand_named:
        return (
            "unlisted_model",
            "Brand is named in the notice, but the recorded model is not among the extracted identifiers. "
            "Extraction or records may be incomplete; review.",
        )
    return None, f"No candidate under rule {RULE_VERSION}."

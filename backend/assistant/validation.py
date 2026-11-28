"""Answer schema and local validation (master guide §8.3, reduced by ADR-0003).

A schema-valid answer is not necessarily true. Every citation must name a source that was
sent and quote its stored text exactly, including citations of the deterministic
`comparison:` source. The summary may not introduce identifiers that appear nowhere in
the stored data. It may not claim that a field recorded on the stock is missing. It may not
give a conclusive assessment while some evidence was omitted from the context. Any failure
turns the answer into an abstention.

Diagnostics are bounded and hold no model-written text. They record error codes, field
names, source IDs and lengths: enough to rebuild an equivalent failing answer for a fake
client, but not the answer itself.
"""

import json
import re
from dataclasses import dataclass, field

ASSESSMENTS = ("possible_match", "identifier_conflict", "insufficient_evidence")
MISSING_FIELDS = ("brand", "model", "serial", "date_code", "upc", "label_photo")
MAX_SUMMARY_CHARS = 1000
MAX_CITATIONS = 12
MAX_QUOTE_CHARS = 300
MAX_CLAIM_CHARS = 300
DIAGNOSTICS_VERSION = 1

ANSWER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["assessment", "summary", "missing_fields", "citations"],
    "properties": {
        "assessment": {"type": "string", "enum": list(ASSESSMENTS)},
        "summary": {"type": "string"},
        "missing_fields": {"type": "array", "items": {"type": "string", "enum": list(MISSING_FIELDS)}},
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["source_id", "quote", "claim"],
                "properties": {
                    "source_id": {"type": "string"},
                    "quote": {"type": "string"},
                    "claim": {"type": "string"},
                },
            },
        },
    },
}

# Identifier-like tokens: at least four characters with both a letter or dash and a digit.
_IDENTIFIER = re.compile(r"\b(?=[A-Za-z0-9-]*\d)(?=[A-Za-z0-9-]*[A-Za-z-])[A-Za-z0-9][A-Za-z0-9-]{3,}\b")
# The prototype can abstain, but it must never clear stock.
_CLEARANCE = re.compile(
    r"\bsafe to (sell|use|keep|stock)\b|\bnot (affected|recalled)\b|\bcleared?\b|\bno action (is )?needed\b",
    re.IGNORECASE,
)
# Missing-field claims. Two shapes: a cue followed by a list of fields in the same clause
# ("obtain the full model number or brand"), or a field followed by a missing verb phrase
# ("the brand is not recorded"). This is a word pattern, not a semantic check; it fails closed.
_FIELD_WORDS = {
    "brand": r"brand",
    "model": r"model(?: number)?s?",
    "serial": r"serial(?: number)?s?",
    "date_code": r"date[ -]?codes?",
    "upc": r"upcs?",
}
_CUE_BEFORE = re.compile(
    r"\b(missing|obtain|need(?:s|ed)?|request|lack(?:s|ing)?|without|unknown|absent)\b([^.;:!?\n]{0,80})",
    re.IGNORECASE,
)
_CUE_AFTER = {
    name: re.compile(
        rf"\b{word}\b(?:\s+\w+){{0,2}}\s+(?:is|are|was|were)\s+(?:still\s+)?"
        r"(?:missing|unknown|absent|not (?:recorded|provided|available|given|shown))\b",
        re.IGNORECASE,
    )
    for name, word in _FIELD_WORDS.items()
}
_SAFE_SOURCE_ID = re.compile(r"^[a-z]+:[0-9a-f-]{36}(?::[a-z0-9_]+)?$")

MESSAGES = {
    "invalid_json": "answer is not valid JSON",
    "not_object": "answer is not a JSON object",
    "keys_mismatch": "answer keys do not match the schema",
    "unknown_assessment": "unknown assessment",
    "summary_invalid": "summary is missing or too long",
    "unknown_missing_field": "unknown missing field",
    "citations_invalid": "citations are not a list of at most 12",
    "citation_shape": "citation does not match the schema",
    "citation_non_text": "citation has a non-text field",
    "quote_invalid": "citation quote is empty or too long",
    "claim_invalid": "citation claim is empty or too long",
    "source_not_provided": "citation names a source that was not provided",
    "source_omitted": "citation names evidence that was omitted from the context",
    "quote_not_in_source": "citation quote does not appear in its source",
    "uncited_answer": "a non-abstaining answer must cite stored evidence",
    "unsupported_identifier": "summary or claims name identifiers not in stored data",
    "clearance": "answer implies clearance, which the assistant may not give",
    "missing_field_present": "answer calls a field missing that the stock record has",
    "omitted_evidence": "a conclusive answer while some evidence was omitted",
    "evidence_uncited": "a conclusive answer that does not cite every evidence item it was given",
}
# Server-generated lists in the response are capped; the context sends at most 20 evidence items.
MAX_LISTED_EVIDENCE = 20


@dataclass
class ValidationResult:
    answer: dict
    errors: list[dict]
    diagnostics: dict = field(default_factory=dict)
    # Evidence sources that were sent but have no exact, validated citation. Server-generated.
    uncited_evidence: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def messages(self) -> list[str]:
        return [_describe(e) for e in self.errors]


def _describe(error: dict) -> str:
    text = MESSAGES[error["code"]]
    if "citation" in error:
        text = f"citation {error['citation']}: {text}"
    if "field" in error:
        text = f"{text} ({error['field']})"
    if "count" in error:
        text = f"{text} ({error['count']})"
    return text


ABSTAIN_SUMMARY = (
    "The assistant's answer could not be verified against the stored evidence, so it is not shown. "
    "Review the evidence manually. This is not a clearance."
)


def abstention(missing_fields=()) -> dict:
    return {
        "assessment": "insufficient_evidence",
        "summary": ABSTAIN_SUMMARY,
        "missing_fields": [m for m in missing_fields if m in MISSING_FIELDS],
        "citations": [],
    }


def _shape_errors(answer) -> list[dict]:
    if not isinstance(answer, dict):
        return [{"code": "not_object"}]
    if set(answer) != set(ANSWER_SCHEMA["required"]):
        return [{"code": "keys_mismatch"}]
    errors = []
    if answer["assessment"] not in ASSESSMENTS:
        errors.append({"code": "unknown_assessment"})
    summary = answer["summary"]
    if not isinstance(summary, str) or not summary.strip() or len(summary) > MAX_SUMMARY_CHARS:
        errors.append({"code": "summary_invalid"})
    missing = answer["missing_fields"]
    if not isinstance(missing, list) or any(m not in MISSING_FIELDS for m in missing):
        errors.append({"code": "unknown_missing_field"})
    citations = answer["citations"]
    if not isinstance(citations, list) or len(citations) > MAX_CITATIONS:
        errors.append({"code": "citations_invalid"})
        return errors
    for index, citation in enumerate(citations):
        if not isinstance(citation, dict) or set(citation) != {"source_id", "quote", "claim"}:
            errors.append({"code": "citation_shape", "citation": index})
        elif not all(isinstance(citation[k], str) for k in citation):
            errors.append({"code": "citation_non_text", "citation": index})
        elif not citation["quote"].strip() or len(citation["quote"]) > MAX_QUOTE_CHARS:
            errors.append({"code": "quote_invalid", "citation": index})
        elif not citation["claim"].strip() or len(citation["claim"]) > MAX_CLAIM_CHARS:
            errors.append({"code": "claim_invalid", "citation": index})
    return errors


def claimed_missing(text: str) -> set[str]:
    """Stock fields the text says are missing, needed or unknown."""
    claimed = set()
    for match in _CUE_BEFORE.finditer(text):
        clause = match.group(2)
        claimed |= {name for name, word in _FIELD_WORDS.items() if re.search(rf"\b{word}\b", clause, re.I)}
    claimed |= {name for name, pattern in _CUE_AFTER.items() if pattern.search(text)}
    return claimed


def _safe_id(value) -> str:
    return value if isinstance(value, str) and _SAFE_SOURCE_ID.fullmatch(value) else "<nonconforming>"


def diagnostics_for(answer, errors: list[dict], sources: dict[str, str], omitted_ids: set[str]) -> dict:
    """Bounded, text-free record of a failure. No summary, claim or quote text is kept."""
    record = {"v": DIAGNOSTICS_VERSION, "errors": errors[:20]}
    if not isinstance(answer, dict):
        return record
    assessment = answer.get("assessment")
    record["assessment"] = assessment if assessment in ASSESSMENTS else "<other>"
    missing = answer.get("missing_fields")
    record["missing_fields"] = (
        [m for m in missing if m in MISSING_FIELDS] if isinstance(missing, list) else []
    )
    summary = answer.get("summary")
    record["summary_chars"] = len(summary) if isinstance(summary, str) else None
    citations = answer.get("citations")
    record["citations"] = []
    for citation in citations[:MAX_CITATIONS] if isinstance(citations, list) else []:
        if not isinstance(citation, dict):
            record["citations"].append({"shape": "not_object"})
            continue
        sid, quote = citation.get("source_id"), citation.get("quote")
        text = sources.get(sid) if isinstance(sid, str) else None
        record["citations"].append(
            {
                "source_id": _safe_id(sid),
                "known": text is not None,
                "omitted": sid in omitted_ids if isinstance(sid, str) else False,
                "quote_chars": len(quote) if isinstance(quote, str) else None,
                "quote_found": bool(text is not None and isinstance(quote, str) and quote and quote in text),
            }
        )
    return record


def validate_answer(
    raw: str,
    sources: dict[str, str],
    *,
    present_fields: set[str] = frozenset(),
    omitted_ids: set[str] = frozenset(),
    omitted_count: int = 0,
    sent_evidence_ids: set[str] = frozenset(),
) -> ValidationResult:
    """Validate one answer. `sent_evidence_ids` are the evidence source IDs actually in the context.

    Coverage rule (conservative, not proof of reasoning): a conclusive answer must cite every
    sent evidence item with an exact, validated quote, or it becomes an abstention.
    """
    all_uncited = sorted(sent_evidence_ids)[:MAX_LISTED_EVIDENCE]
    try:
        answer = json.loads(raw)
    except (TypeError, ValueError):
        errors = [{"code": "invalid_json"}]
        diagnostics = {"v": DIAGNOSTICS_VERSION, "errors": errors}
        return ValidationResult(abstention(), errors, diagnostics, all_uncited)
    errors = _shape_errors(answer)
    if errors:
        diagnostics = diagnostics_for(answer, errors, sources, omitted_ids)
        return ValidationResult(abstention(), errors, diagnostics, all_uncited)

    cited = set()
    for index, citation in enumerate(answer["citations"]):
        text = sources.get(citation["source_id"])
        if citation["source_id"] in omitted_ids:
            errors.append({"code": "source_omitted", "citation": index})
        elif text is None:
            errors.append({"code": "source_not_provided", "citation": index})
        elif citation["quote"] not in text:
            errors.append({"code": "quote_not_in_source", "citation": index})
        else:
            cited.add(citation["source_id"])
    uncited = sorted(set(sent_evidence_ids) - cited)[:MAX_LISTED_EVIDENCE]

    conclusive = answer["assessment"] != "insufficient_evidence"
    if conclusive and not answer["citations"]:
        errors.append({"code": "uncited_answer"})
    if conclusive and omitted_count > 0:
        errors.append({"code": "omitted_evidence"})
    if conclusive and uncited:
        errors.append({"code": "evidence_uncited", "count": len(uncited)})

    stored = "\n".join(sources.values()).lower()
    user_text = " ".join([answer["summary"], *(c["claim"] for c in answer["citations"])])
    if any(t.lower() not in stored for t in _IDENTIFIER.findall(user_text)):
        errors.append({"code": "unsupported_identifier"})
    if _CLEARANCE.search(user_text):
        errors.append({"code": "clearance"})
    wrongly_missing = (set(answer["missing_fields"]) | claimed_missing(user_text)) & set(present_fields)
    for name in sorted(wrongly_missing):
        errors.append({"code": "missing_field_present", "field": name})

    if errors:
        diagnostics = diagnostics_for(answer, errors, sources, omitted_ids)
        kept = [m for m in answer["missing_fields"] if m not in present_fields]
        return ValidationResult(abstention(kept), errors, diagnostics, uncited)
    return ValidationResult(answer, [], {}, uncited)

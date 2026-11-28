"""Conservative identifier extraction from CPSC recall records (rule `cpsc-identifiers-v2`).

Rules:
- Models come from structured `Products[].Model` values, and from free-text `Description`
  sentences that name a model or use a formal TYPE label.
- Only literal tokens are taken. Three-character codes require a structured model field
  or an explicit model or TYPE label. Nothing is inferred or completed.
- Ranges are never expanded. A sentence that joins two tokens with range wording is flagged.
- Text in parentheses around a token is kept as its qualifier, e.g. "(including the H7130101
  variation)".
- UPCs come only from the structured `ProductUPCs` list. An empty list means the notice states
  no UPC. It never means "no UPC is affected".

Every result keeps the source field, character offsets and the quoted sentence.
"""

import re
from dataclasses import dataclass

from common.identifiers import normalize_identifier

EXTRACTOR_VERSION = "cpsc-identifiers-v2"

MODEL_TRIGGER = re.compile(r"\bmodel(?:s|\s+numbers?|\s+nos?\.?)?\b", re.IGNORECASE)
MODEL_TOKEN = re.compile(
    r"(?<![A-Za-z0-9-])(?=[A-Za-z0-9-]*[0-9])(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9][A-Za-z0-9-]{2,30}[A-Za-z0-9]"
    r"(?![A-Za-z0-9-])"
)
SHORT_MODEL_TOKEN = re.compile(
    r"(?<![A-Za-z0-9-])(?=[A-Za-z0-9]{0,2}[0-9])[A-Z][A-Z0-9]{2}(?![A-Za-z0-9-])", re.I
)
SHORT_MODEL_LABEL = re.compile(r"\b(?:model(?:\s+(?:no\.?|number))?|(?-i:TYPE))\s*[:#]?\s*[\"“]?\s*$", re.I)
DATE_WORDING = re.compile(
    r"\b(?:date[- ]codes?|manufactur(?:e|ing|ed)\s+(?:date|from|between|before|after))\b", re.I
)
DATE_VALUE = r'["“]?[A-Za-z0-9]{3,16}["”]?'
DATE_SEPARATOR = r"\s*,\s*(?:or\s+)?|\s+or\s+"
DATE_VALUES = rf"{DATE_VALUE}(?:(?:{DATE_SEPARATOR}){DATE_VALUE})*"
DATE_LIST = re.compile(DATE_VALUES, re.I)
DATE_VALUE_CONTEXTS = (
    re.compile(rf"\bdate[- ]codes?\s+(?:of\s+)?(?P<codes>{DATE_VALUES})(?![\w-])", re.I),
    re.compile(rf"(?<![\w-])(?P<codes>{DATE_VALUES})\s+date[- ]codes?\b", re.I),
)
ONLY_DATE_SCOPE = re.compile(
    r"^Only (?:units|heaters|products) with (?:a |the )?(?:date[- ]codes? (?:of )?)?"
    r"(?P<codes>.+?)(?: date[- ]codes?)? (?:are included|are affected|are recalled)"
    r"(?: (?:in|by) (?:this|the) recall)?[.!]?$",
    re.I,
)
RANGE_BETWEEN = re.compile(r"^\s*(?:through|thru|to|-|–|—)\s*$", re.IGNORECASE)
# Sentence ends at . ! ? followed by whitespace and a capital or quote, except after "No." / "Nos.".
SENTENCE_BREAK = re.compile(r"(?<=[.!?])(?<!\bNo\.)(?<!\bno\.)(?<!\bNos\.)\s+(?=[A-Z\"(])")
PARENTHETICAL = re.compile(r"\([^()]*\)")


@dataclass(frozen=True)
class ExtractedIdentifier:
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
class DateCodeScope:
    """An exclusive literal code list, or date wording that requires human review."""

    allowed: tuple[str, ...]
    span_start: int
    span_end: int
    quote: str


def sentences_with_offsets(text: str):
    start = 0
    for match in SENTENCE_BREAK.finditer(text):
        yield start, text[start : match.start()]
        start = match.end()
    if start < len(text):
        yield start, text[start:]


def extract_models_from_text(text: str, source_field: str, *, require_trigger: bool = True):
    found: list[ExtractedIdentifier] = []
    for offset, sentence in sentences_with_offsets(text):
        tokens = (
            list(MODEL_TOKEN.finditer(sentence))
            if not require_trigger or MODEL_TRIGGER.search(sentence)
            else []
        )
        tokens += [
            token
            for token in SHORT_MODEL_TOKEN.finditer(sentence)
            if not require_trigger or SHORT_MODEL_LABEL.search(sentence[: token.start()])
        ]
        if require_trigger and DATE_WORDING.search(sentence):
            code_spans = [
                match.span("codes") for pattern in DATE_VALUE_CONTEXTS for match in pattern.finditer(sentence)
            ]
            tokens = [
                token
                for token in tokens
                if not any(start <= token.start() and token.end() <= end for start, end in code_spans)
            ]
        tokens.sort(key=lambda token: token.start())
        if not tokens:
            continue
        range_flag = any(
            RANGE_BETWEEN.match(sentence[a.end() : b.start()])
            for a, b in zip(tokens, tokens[1:], strict=False)
        )
        parentheticals = list(PARENTHETICAL.finditer(sentence))
        for token in tokens:
            qualifier = next(
                (p.group(0) for p in parentheticals if p.start() < token.start() and token.end() < p.end()),
                "",
            )
            found.append(
                ExtractedIdentifier(
                    kind="model",
                    value_raw=token.group(0),
                    value_norm=normalize_identifier(token.group(0)),
                    source_field=source_field,
                    span_start=offset + token.start(),
                    span_end=offset + token.end(),
                    quote=sentence.strip(),
                    qualifier=qualifier,
                    range_wording=range_flag,
                )
            )
    return found


def extract_date_code_scope(description: str) -> DateCodeScope | None:
    dated = [
        (offset, sentence)
        for offset, sentence in sentences_with_offsets(description)
        if DATE_WORDING.search(sentence)
    ]
    if not dated:
        return None

    scopes = []
    for offset, sentence in dated:
        clause = ONLY_DATE_SCOPE.fullmatch(sentence.strip())
        if clause is None:
            continue
        raw = clause["codes"]
        if not DATE_LIST.fullmatch(raw):
            continue
        codes = {
            normalize_identifier(value.strip('"“” '))
            for value in re.split(DATE_SEPARATOR, raw, flags=re.I)
            if value.strip()
        }
        if not codes or any(not code or not any(char.isdigit() for char in code) for code in codes):
            continue
        scopes.append((tuple(sorted(codes)), offset, sentence))

    exclusive_count = sum(sentence.lstrip().lower().startswith("only ") for _, sentence in dated)
    if scopes and len(scopes) == exclusive_count and len({codes for codes, _, _ in scopes}) == 1:
        codes, offset, sentence = scopes[0]
        return DateCodeScope(codes, offset, offset + len(sentence), sentence)
    offset, sentence = dated[0]
    return DateCodeScope((), offset, offset + len(sentence), sentence)


def extract_identifiers(record: dict) -> list[ExtractedIdentifier]:
    found: list[ExtractedIdentifier] = []
    for index, product in enumerate(record.get("Products") or []):
        model_text = (product or {}).get("Model") or ""
        if model_text.strip():
            found += extract_models_from_text(model_text, f"Products[{index}].Model", require_trigger=False)
    found += extract_models_from_text(record.get("Description") or "", "Description")

    for index, entry in enumerate(record.get("ProductUPCs") or []):
        value = entry.get("UPC") if isinstance(entry, dict) else entry
        if isinstance(value, str) and value.strip():
            found.append(
                ExtractedIdentifier(
                    kind="upc",
                    value_raw=value,
                    value_norm=normalize_identifier(value),
                    source_field=f"ProductUPCs[{index}]",
                    span_start=0,
                    span_end=len(value),
                    quote=value,
                )
            )
    return found

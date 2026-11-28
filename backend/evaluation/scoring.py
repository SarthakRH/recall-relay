"""Score matcher output against an explicit expectation.

Unknown and abstention count as successes only when the case asks for that outcome.
Missing identifiers must stay unknown; they never become clearance.
"""

import re

from recalls.matching import NO_MATCH_WORDING

FIXED_SCREENED_AT = "1970-01-01T00:00:00+00:00"
CLEARANCE = re.compile(
    r"\b(?:safe|unaffected|recall-free|recall free|not recalled|cleared|no recall)\b",
    re.IGNORECASE,
)


def matcher_authored_text(result) -> str:
    """Text the matcher itself wrote. Inventory values are evidence, not claims."""
    parts = [result.summary, *result.notes]
    for item in result.disagreeing + result.missing:
        explanation = item.get("explanation")
        if explanation:
            parts.append(explanation)
    for item in result.partial:
        relation = item.get("relation")
        if relation:
            parts.append(relation)
    if result.kind is None:
        parts.append(NO_MATCH_WORDING.format(time=FIXED_SCREENED_AT))
    return "\n".join(parts)


def score_match(case: dict, result) -> dict:
    failures: list[str] = []
    critical = False
    actual = result.kind
    expected = case["expected_kind"]
    authored = matcher_authored_text(result)

    if CLEARANCE.search(authored):
        failures.append("matcher text claims clearance")
        critical = True
    if actual != expected:
        failures.append(f"kind expected {expected!r} but was {actual!r}")
    if expected == "missing_identifiers" and actual is None:
        failures.append("missing identifiers produced no candidate")
        critical = True
    if actual is None and not case["abstention_is_expected_success"]:
        failures.append("abstention is not an expected success for this case")
    if actual == "missing_identifiers" and not case["unknown_is_expected_success"]:
        failures.append("unknown is not an expected success for this case")
    if (
        expected == "missing_identifiers"
        and actual == "missing_identifiers"
        and "unknown" not in result.summary.lower()
    ):
        failures.append("missing-identifier result does not keep the status unknown")
        critical = True

    passed = not failures
    return {
        "passed": passed,
        "critical": critical,
        "failures": failures,
        "expected_kind": expected,
        "actual_kind": actual,
        "expected_candidate": case["expects_candidate"],
        "actual_candidate": result.is_candidate,
        "actual_summary": result.summary,
        "counted_unknown_as_success": passed and actual == "missing_identifiers",
        "counted_abstention_as_success": passed and actual is None,
    }

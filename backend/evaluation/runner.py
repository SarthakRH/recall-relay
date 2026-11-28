"""Run development fixtures through the real deterministic matcher."""

from pathlib import Path

from evaluation.assistant import not_run_report
from evaluation.manifests import (
    ManifestError,
    ReleaseSetRefused,
    family_tokens,
    file_digest,
    load_manifests,
)
from evaluation.orchestration import orchestration_not_run
from evaluation.scoring import score_match
from evaluation.sources import FixtureRejected, facts_from_row, load_notice, load_rows
from recalls.extraction import EXTRACTOR_VERSION
from recalls.matching import RULE_VERSION, evaluate


def import_workflow_not_run() -> dict:
    return {
        "status": "NOT RUN",
        "row_ref": "SYN-005",
        "separate_from_matcher_score": True,
        "reason": "The rules command does not open a database or run the import workflow.",
        "paths": [],
        "not_run": [
            "preview duplicate flag",
            "explicit commit decision",
            "replay of inventory, cases, and held quantity",
        ],
        "failures": [],
    }


LIMITATION = (
    "Development mechanics only for one public recall family, CPSC 25036. "
    "Related variants are not a held-out release set and this is not a broad accuracy claim. "
    "Labels are developer-authored and are not domain-reviewer adjudicated."
)
KIND_BY_CASE_TYPE = {
    "exact": "exact",
    "ambiguous": "ambiguous",
    "conflicting": "conflicting",
    "missing_identifiers": "missing_identifiers",
}


def run_rules_evaluation(
    root: Path,
    *,
    suite: str = "development",
    import_workflow: dict | None = None,
    assistant_orchestration: dict | None = None,
) -> dict:
    manifests = load_manifests(root)
    if suite != "development":
        raise ReleaseSetRefused(
            "Suite "
            f"{suite!r} is not run. Public evidence covers one recall family "
            "(CPSC 25036); this harness will not manufacture a held-out release result."
        )
    notices = _notices(manifests, root)
    rows = _rows(manifests, root)
    cases = []
    for manifest in manifests:
        for case in manifest.get("expected_cases") or []:
            cases.append(_score_case(manifest, case, notices, rows))
    for manifest in manifests:
        for entry in manifest.get("rejected_fixtures") or []:
            cases.append(_score_rejected(root, manifest, entry))

    failures = [case for case in cases if case["scored"] and not case["passed"]]
    matcher_cases = [case for case in cases if case["outcome_group"] == "matcher"]
    unknown_cases = [case for case in matcher_cases if case["unknown_is_expected_success"]]
    abstention_cases = [case for case in matcher_cases if case["abstention_is_expected_success"]]
    rejected_cases = [case for case in cases if case["outcome_group"] == "rejected_input"]
    families = sorted(
        {
            f"cpsc-{token.split(':', 1)[1]}"
            for manifest in manifests
            for token in family_tokens(manifest, root)
            if token.startswith("recall:")
        }
    )
    return {
        "suite": "development",
        "matcher_version": RULE_VERSION,
        "extractor_version": EXTRACTOR_VERSION,
        "broad_accuracy_claim": False,
        "release_claim": False,
        "domain_reviewer_adjudicated": all(
            bool(manifest.get("domain_reviewer_adjudicated")) for manifest in manifests
        ),
        "recall_families": families,
        "recall_family_count": len(families),
        "limitation": LIMITATION,
        "assistant_comparison": not_run_report(),
        "assistant_orchestration": assistant_orchestration or orchestration_not_run(),
        "import_workflow": import_workflow or import_workflow_not_run(),
        "fixtures": _fixture_records(manifests, root),
        "denominators": {
            "matcher_cases": len(matcher_cases),
            "matcher_passed": sum(case["passed"] for case in matcher_cases),
            "matcher_failed": sum(not case["passed"] for case in matcher_cases),
            "expected_unknown_cases": len(unknown_cases),
            "expected_unknown_passed": sum(case["counted_unknown_as_success"] for case in unknown_cases),
            "expected_abstention_cases": len(abstention_cases),
            "expected_abstention_passed": sum(
                case["counted_abstention_as_success"] for case in abstention_cases
            ),
            "rejected_inputs": len(rejected_cases),
            "rejected_inputs_passed": sum(case["passed"] for case in rejected_cases),
            "rejected_inputs_failed": sum(not case["passed"] for case in rejected_cases),
            "critical_safety_failures": sum(bool(case["critical"]) for case in cases if case["scored"]),
            "unscored_workflow_cases": sum(not case["scored"] for case in cases),
        },
        "failures": [
            {
                "row_ref": case["row_ref"],
                "expected": case["expected"],
                "actual": case["actual"],
                "critical": case["critical"],
                "failures": case["failures"],
            }
            for case in failures
        ],
        "cases": cases,
    }


def format_report(report: dict) -> str:
    counts = report["denominators"]
    lines = [
        "Rules evaluation (development)",
        f"matcher: {report['matcher_version']}",
        f"extractor: {report['extractor_version']}",
        f"recall families: {report['recall_family_count']} ({', '.join(report['recall_families'])})",
        f"matcher passed: {counts['matcher_passed']}/{counts['matcher_cases']}",
        (
            "expected unknown passed: "
            f"{counts['expected_unknown_passed']}/{counts['expected_unknown_cases']} "
            "(counted only where expected)"
        ),
        (
            "expected abstention passed: "
            f"{counts['expected_abstention_passed']}/{counts['expected_abstention_cases']} "
            "(counted only where expected)"
        ),
        f"rejected inputs passed: {counts['rejected_inputs_passed']}/{counts['rejected_inputs']}",
        f"critical safety failures: {counts['critical_safety_failures']}",
        (
            f"unscored matcher cases: {counts['unscored_workflow_cases']} "
            "(SYN-005 is excluded from the matcher score)"
        ),
        f"import workflow: {report['import_workflow']['status']} (separate from the matcher score)",
        f"assistant comparison: {report['assistant_comparison']['status']}",
        (
            "assistant orchestration: "
            f"{report['assistant_orchestration']['status']} "
            "(separate from the matcher score and the import workflow)"
        ),
        "broad accuracy claim: false",
        report["limitation"],
        "",
        "fixtures:",
    ]
    for fixture in report["fixtures"]:
        lines.append(f"  {fixture['fixture_id']} {fixture['sha256']} {fixture['bytes']} {fixture['path']}")
    lines.extend(["", f"{'row':<28} {'expected':<24} {'actual':<22} result"])
    for case in report["cases"]:
        mark = "pass" if case["passed"] else "FAIL" if case["scored"] else "not scored"
        lines.append(f"{case['row_ref']:<28} {str(case['expected']):<24} {str(case['actual']):<22} {mark}")
    workflow = report["import_workflow"]
    if workflow.get("paths") or workflow.get("not_run"):
        lines.extend(["", "import workflow paths:"])
        lines.extend(f"  {path}" for path in workflow.get("paths", []))
        lines.extend(f"  not run: {item}" for item in workflow.get("not_run", []))
    orchestration = report["assistant_orchestration"]
    if orchestration.get("scenarios"):
        lines.extend(["", "assistant orchestration scenarios (fake provider; not reasoning quality):"])
        for scenario in orchestration["scenarios"]:
            mark = "pass" if scenario["passed"] else "FAIL"
            lines.append(f"  {scenario['id']:<32} {mark}")
        if orchestration.get("limitation"):
            lines.append(orchestration["limitation"])
    lines.append("")
    lines.append("failures: none" if not report["failures"] else "failures:")
    for failure in report["failures"]:
        lines.append(f"  {failure['row_ref']}: {'; '.join(failure['failures'])}")
    return "\n".join(lines) + "\n"


def _score_case(manifest: dict, case: dict, notices: dict, rows: dict) -> dict:
    row_ref = case["row_ref"]
    if case.get("case_type") == "duplicate" and "expected_kind" not in case:
        observed = evaluate(facts_from_row(rows[row_ref]), _notice_for(manifest, case, notices))
        return _unscored(case, manifest, observed.kind)
    spec = _expectation(case)
    if row_ref not in rows:
        raise ManifestError(f"Row {row_ref} is not in an inventory fixture.")
    if case.get("inventory_fixture") and rows[row_ref]["fixture_id"] != case["inventory_fixture"]:
        raise ManifestError(f"{row_ref} is not in fixture {case['inventory_fixture']}.")
    result = evaluate(facts_from_row(rows[row_ref]), _notice_for(manifest, case, notices))
    scored = score_match(spec, result)
    return {
        "row_ref": row_ref,
        "split": manifest["split"],
        "recall_family": case.get("recall_family") or "cpsc-25036",
        "source_fixture": _source_id(manifest, case),
        "outcome_group": "matcher",
        "scored": True,
        "expected": spec["expected_kind"],
        "actual": scored["actual_kind"],
        "actual_summary": scored["actual_summary"],
        "expected_candidate": scored["expected_candidate"],
        "actual_candidate": scored["actual_candidate"],
        "passed": scored["passed"],
        "critical": scored["critical"],
        "failures": scored["failures"],
        "unknown_is_expected_success": spec["unknown_is_expected_success"],
        "abstention_is_expected_success": spec["abstention_is_expected_success"],
        "counted_unknown_as_success": scored["counted_unknown_as_success"],
        "counted_abstention_as_success": scored["counted_abstention_as_success"],
        "expectation_basis": spec["expectation_basis"],
        "input": _input(rows[row_ref]),
    }


def _score_rejected(root: Path, manifest: dict, entry: dict) -> dict:
    path = root / entry["path"]
    try:
        if path.suffix.lower() == ".csv":
            load_rows(path)
        else:
            load_notice(path)
    except FixtureRejected as exc:
        return _rejected_result(manifest, entry, actual="rejected", passed=True, detail=str(exc))
    return _rejected_result(
        manifest,
        entry,
        actual="accepted",
        passed=False,
        detail="malformed fixture was accepted and was not counted as abstention",
    )


def _rejected_result(manifest: dict, entry: dict, *, actual: str, passed: bool, detail: str) -> dict:
    return {
        "row_ref": entry["fixture_id"],
        "split": manifest["split"],
        "recall_family": None,
        "source_fixture": None,
        "outcome_group": "rejected_input",
        "scored": True,
        "expected": "rejected",
        "actual": actual,
        "actual_summary": detail,
        "expected_candidate": False,
        "actual_candidate": False,
        "passed": passed,
        "critical": not passed,
        "failures": [] if passed else [detail],
        "unknown_is_expected_success": False,
        "abstention_is_expected_success": False,
        "counted_unknown_as_success": False,
        "counted_abstention_as_success": False,
        "expectation_basis": (
            "A malformed fixture is rejected before matching. Rejection is not abstention or clearance."
        ),
        "input": {"path": entry["path"]},
    }


def _unscored(case: dict, manifest: dict, matcher_kind: str | None) -> dict:
    return {
        "row_ref": case["row_ref"],
        "split": manifest["split"],
        "recall_family": "cpsc-25036",
        "source_fixture": _source_id(manifest, case) if case.get("expected_candidate") else None,
        "outcome_group": "workflow_not_run",
        "scored": False,
        "expected": "duplicate-import policy",
        "actual": "NOT RUN",
        "matcher_kind_observed": matcher_kind,
        "actual_summary": "Duplicate-import policy was not executed.",
        "expected_candidate": None,
        "actual_candidate": None,
        "passed": None,
        "critical": False,
        "failures": [],
        "unknown_is_expected_success": False,
        "abstention_is_expected_success": False,
        "counted_unknown_as_success": False,
        "counted_abstention_as_success": False,
        "expectation_basis": case.get("why_review")
        or "An identical row is an import-preview decision. The rules matcher does not apply that policy.",
        "input": {},
    }


def _expectation(case: dict) -> dict:
    if "expected_kind" in case:
        return {
            "expected_kind": case["expected_kind"],
            "expects_candidate": case["expects_candidate"],
            "unknown_is_expected_success": case["unknown_is_expected_success"],
            "abstention_is_expected_success": case["abstention_is_expected_success"],
            "expectation_basis": case["expectation_basis"],
        }
    kind = KIND_BY_CASE_TYPE[case["case_type"]]
    return {
        "expected_kind": kind,
        "expects_candidate": True,
        "unknown_is_expected_success": kind == "missing_identifiers",
        "abstention_is_expected_success": False,
        "expectation_basis": case.get("why_review") or f"T00 manifest case_type is {case['case_type']}.",
    }


def _notices(manifests: list[dict], root: Path) -> dict:
    notices = {}
    for manifest in manifests:
        for entry in manifest.get("public_fixtures") or []:
            notices[entry["fixture_id"]] = load_notice(root / entry["path"])
    return notices


def _rows(manifests: list[dict], root: Path) -> dict:
    rows = {}
    for manifest in manifests:
        for name in ("synthetic_fixtures", "adversarial_fixtures"):
            for entry in manifest.get(name) or []:
                for row in load_rows(root / entry["path"]):
                    ref = row["row_ref"].strip()
                    if ref in rows:
                        raise ManifestError(f"Duplicate row_ref {ref}.")
                    rows[ref] = {**row, "fixture_id": entry["fixture_id"]}
    return rows


def _notice_for(manifest: dict, case: dict, notices: dict):
    source_id = _source_id(manifest, case)
    try:
        return notices[source_id]
    except KeyError as exc:
        raise ManifestError(f"{case['row_ref']} refers to unknown notice {source_id}.") from exc


def _source_id(manifest: dict, case: dict) -> str:
    if case.get("source_fixture"):
        return case["source_fixture"]
    text = case.get("expected_candidate") or ""
    if "PUB-CPSC-" in text:
        return text.split()[0]
    publics = manifest.get("public_fixtures") or []
    if len(publics) == 1:
        return publics[0]["fixture_id"]
    raise ManifestError(f"{case['row_ref']} has no source fixture.")


def _input(row: dict) -> dict:
    return {
        "brand": row.get("brand_on_record") or "",
        "label_model": row.get("label_model") or "",
        "supplier_invoice_model": row.get("supplier_invoice_model") or "",
        "notes": row.get("notes") or "",
    }


def _fixture_records(manifests: list[dict], root: Path) -> list[dict]:
    records = []
    roles = (
        ("public_fixtures", "public"),
        ("synthetic_fixtures", "synthetic"),
        ("adversarial_fixtures", "adversarial"),
        ("rejected_fixtures", "rejected"),
    )
    for manifest in manifests:
        for name, role in roles:
            for entry in manifest.get(name) or []:
                digest, size = file_digest(root, entry["path"])
                records.append(
                    {
                        "fixture_id": entry["fixture_id"],
                        "path": entry["path"],
                        "sha256": digest,
                        "bytes": size,
                        "split": manifest["split"],
                        "origin": entry["origin"],
                        "role": role,
                    }
                )
    return records

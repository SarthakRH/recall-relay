import hashlib
import json
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from evaluation.manifests import (
    HashMismatch,
    ManifestError,
    ReleaseSetRefused,
    SplitContamination,
    validate_manifests,
)
from evaluation.runner import run_rules_evaluation
from evaluation.scoring import score_match
from recalls.matching import evaluate

ROOT = Path(__file__).resolve().parents[3]
PUBLIC_SHA = "557939FB61018F34AF2F459B280A2804650F3D909E7E001035D5855164DD4E3D"


def _notice(recall: str) -> bytes:
    return json.dumps(
        [{"RecallNumber": recall, "Title": "T", "Description": "No model number here."}]
    ).encode()


def _write(root: Path, relative: str, raw: bytes) -> dict:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return {
        "fixture_id": "PUB-CPSC-25036",
        "path": relative,
        "origin": "PUBLIC - test fixture bytes",
        "sha256": hashlib.sha256(raw).hexdigest().upper(),
        "bytes": len(raw),
        "recall_number": "25036",
    }


def _manifest(split: str, public: dict, **extra) -> dict:
    body = {
        "manifest_version": 1,
        "labeler": "Developer",
        "split": split,
        "public_fixtures": [public],
    }
    body.update(extra)
    return body


def test_development_suite_uses_the_real_matcher_and_explicit_expectations():
    from evaluation import runner

    assert runner.evaluate is evaluate
    report = run_rules_evaluation(ROOT)
    by_ref = {case["row_ref"]: case for case in report["cases"]}

    assert report["matcher_version"] == "match-v2"
    assert report["extractor_version"] == "cpsc-identifiers-v2"
    assert report["assistant_comparison"]["status"] == "NOT RUN"
    assert report["assistant_comparison"]["comparisons"] == []
    assert report["broad_accuracy_claim"] is False
    assert report["release_claim"] is False
    assert report["recall_families"] == ["cpsc-25036"]
    assert report["failures"] == []
    assert report["denominators"] == {
        "matcher_cases": 18,
        "matcher_passed": 18,
        "matcher_failed": 0,
        "expected_unknown_cases": 3,
        "expected_unknown_passed": 3,
        "expected_abstention_cases": 2,
        "expected_abstention_passed": 2,
        "rejected_inputs": 2,
        "rejected_inputs_passed": 2,
        "rejected_inputs_failed": 0,
        "critical_safety_failures": 0,
        "unscored_workflow_cases": 1,
    }
    assert by_ref["SYN-001"]["actual"] == "exact"
    assert by_ref["SYN-004"]["counted_unknown_as_success"] is True
    assert "unknown" in by_ref["SYN-004"]["actual_summary"].lower()
    assert by_ref["SYN-005"]["actual"] == "NOT RUN"
    assert by_ref["SYN-005"]["matcher_kind_observed"] == "exact"
    assert by_ref["SYN-005"]["scored"] is False
    assert report["import_workflow"]["status"] == "NOT RUN"
    assert report["import_workflow"]["separate_from_matcher_score"] is True
    assert by_ref["SYN-DEV-NOMATCH"]["counted_abstention_as_success"] is True
    assert by_ref["SYN-DEV-BLANK"]["counted_unknown_as_success"] is True
    assert by_ref["SYN-ADV-MODEL"]["actual"] == "ambiguous"
    assert by_ref["SYN-ADV-RELEASE"]["counted_abstention_as_success"] is True
    assert by_ref["SYN-MALFORMED-NOTICE-001"]["actual"] == "rejected"
    assert by_ref["SYN-MALFORMED-NOTICE-001"]["counted_abstention_as_success"] is False
    public = next(item for item in report["fixtures"] if item["fixture_id"] == "PUB-CPSC-25036")
    assert (public["sha256"], public["bytes"]) == (PUBLIC_SHA, 3834)
    assert hashlib.sha256((ROOT / public["path"]).read_bytes()).hexdigest().upper() == PUBLIC_SHA


def test_unknown_and_clearance_are_not_silent_successes():
    missing = _result("missing_identifiers")
    exact_case = {
        "expected_kind": "exact",
        "expects_candidate": True,
        "unknown_is_expected_success": False,
        "abstention_is_expected_success": False,
    }
    unknown = score_match(exact_case, missing)
    assert unknown["passed"] is False
    assert unknown["counted_unknown_as_success"] is False

    cleared = score_match(exact_case, _result("exact", "This item is safe."))
    assert cleared["critical"] is True

    abstained = score_match(
        {
            "expected_kind": "missing_identifiers",
            "expects_candidate": True,
            "unknown_is_expected_success": True,
            "abstention_is_expected_success": False,
        },
        _result(None, "No candidate under rule match-v1."),
    )
    assert abstained["critical"] is True
    assert abstained["counted_abstention_as_success"] is False


def test_invalid_manifest_is_rejected(tmp_path):
    with pytest.raises(ManifestError, match="labeler"):
        validate_manifests([{"manifest_version": 1, "split": "development"}], tmp_path)


def test_changed_hash_is_rejected(tmp_path):
    public = _write(tmp_path, "evaluation/fixtures/public/tiny.json", _notice("25036"))
    public["sha256"] = "0" * 64
    with pytest.raises(HashMismatch):
        validate_manifests([_manifest("development", public)], tmp_path)


def test_same_family_cannot_cross_splits(tmp_path):
    raw = _notice("25036")
    dev = _write(tmp_path, "evaluation/fixtures/public/dev.json", raw)
    held = _write(tmp_path, "evaluation/fixtures/public/held.json", raw)
    held["fixture_id"] = "PUB-CPSC-99999"
    held["recall_number"] = "99999"
    with pytest.raises(SplitContamination):
        validate_manifests([_manifest("development", dev), _manifest("held-out", held)], tmp_path)


def test_single_family_held_out_is_not_a_release_set(tmp_path):
    public = _write(tmp_path, "evaluation/fixtures/public/only.json", _notice("25036"))
    with pytest.raises(ReleaseSetRefused, match="not a credible held-out release set"):
        validate_manifests([_manifest("held-out", public)], tmp_path)


def test_manifest_cannot_count_unknown_for_an_exact_case(tmp_path):
    raw = b"SYNTHETIC DEMO DATA - NOT REAL STOCK\n"
    path = tmp_path / "evaluation/fixtures/synthetic/row.csv"
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)
    manifest = _manifest(
        "development",
        _write(tmp_path, "evaluation/fixtures/public/tiny.json", _notice("11111")),
        synthetic_fixtures=[
            {
                "fixture_id": "SYN-X",
                "path": "evaluation/fixtures/synthetic/row.csv",
                "origin": "SYNTHETIC - test",
                "sha256": hashlib.sha256(raw).hexdigest().upper(),
                "bytes": len(raw),
            }
        ],
        expected_cases=[
            {
                "row_ref": "X",
                "inventory_fixture": "SYN-X",
                "expected_kind": "exact",
                "expects_candidate": True,
                "unknown_is_expected_success": True,
                "abstention_is_expected_success": False,
                "expectation_basis": "This flag is not allowed for an exact case.",
            }
        ],
    )
    with pytest.raises(ManifestError, match="Unknown counts as success only"):
        validate_manifests([manifest], tmp_path)


def test_command_refuses_a_simulated_assistant_and_a_release_suite(tmp_path):
    with pytest.raises(CommandError, match="NOT RUN"):
        call_command("evaluate_agent", "--assistant", "simulated")
    destination = tmp_path / "report.json"
    with pytest.raises(CommandError, match="will not manufacture"):
        call_command("evaluate_agent", "--suite", "release", "--json-out", str(destination))
    assert not destination.exists()


def test_command_writes_the_development_report(tmp_path):
    destination = tmp_path / "report.json"
    call_command("evaluate_agent", "--suite", "development", "--json-out", str(destination))
    report = json.loads(destination.read_text(encoding="utf-8"))
    assert report["denominators"]["matcher_failed"] == 0
    assert report["assistant_comparison"]["status"] == "NOT RUN"
    assert report["assistant_orchestration"]["status"] == "NOT RUN"
    assert report["import_workflow"]["status"] == "NOT RUN"


class _Result:
    def __init__(self, kind, summary):
        self.kind = kind
        self.summary = summary
        self.notes = []
        self.matched = []
        self.partial = []
        self.disagreeing = []
        self.missing = []

    @property
    def is_candidate(self):
        return self.kind is not None


def _result(kind, summary="Status is unknown."):
    return _Result(kind, summary)

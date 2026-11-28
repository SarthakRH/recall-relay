"""The development command runs the real assistant path once and keeps the scores separate."""

import json
from pathlib import Path

import pytest
from django.core.management import call_command

pytestmark = pytest.mark.django_db(transaction=True)
ROOT = Path(__file__).resolve().parents[3]


def test_orchestration_report_stays_separate_from_matcher_and_workflow():
    call_command("evaluate_agent", "--suite", "development", "--assistant", "orchestration")
    report = json.loads((ROOT / ".local" / "results" / "rules-evaluation.json").read_text(encoding="utf-8"))
    orchestration = report["assistant_orchestration"]
    assert report["denominators"]["matcher_passed"] == 18
    assert report["denominators"]["matcher_failed"] == 0
    assert report["import_workflow"]["status"] == "NOT RUN"
    assert report["assistant_comparison"]["status"] == "NOT RUN"
    assert report["broad_accuracy_claim"] is False
    assert report["recall_family_count"] == 1
    assert orchestration["status"] == "passed", orchestration["failures"]
    assert orchestration["separate_from_matcher_score"] is True
    assert orchestration["separate_from_import_workflow"] is True
    assert orchestration["reasoning_quality_claim"] is False
    assert orchestration["held_out_claim"] is False
    assert orchestration["workflow_rows_unchanged"] is True
    assert orchestration["fake_provider"] == "tests.assistant_fakes.ScriptedClient"
    assert [scenario["id"] for scenario in orchestration["scenarios"]] == [
        "supported_evidence",
        "missing_information",
        "embedded_instructions",
        "stale_case_change",
        "cancellation",
        "tool_limit",
        "attempt_limit",
        "budget_limit",
        "duplicate_delivery",
        "uncertain_provider",
        "tenant_boundary",
        "membership_boundary",
    ]
    assert all(scenario["passed"] for scenario in orchestration["scenarios"])

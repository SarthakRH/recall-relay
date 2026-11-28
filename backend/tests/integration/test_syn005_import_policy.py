"""Close the SYN-005 policy with the real import workflow, outside the matcher score."""

import json
from pathlib import Path

import pytest

from evaluation.import_workflow import run_syn005_import_policy
from evaluation.runner import run_rules_evaluation

pytestmark = pytest.mark.django_db
ROOT = Path(__file__).resolve().parents[3]


def test_syn005_duplicate_policy_uses_the_import_workflow(tenant_a):
    workflow = run_syn005_import_policy(tenant_a)

    assert workflow["separate_from_matcher_score"] is True
    assert workflow["status"] == "passed", workflow["failures"]
    assert workflow["observed"] == {
        "preview_status": "previewed",
        "excluded_row_numbers": [6],
        "inventory_quantity": 4,
        "inventory_items": 4,
        "cases": 1,
        "holds": 1,
        "held_quantity": 4,
        "replayed": True,
    }
    assert any("distinct provenance" in item for item in workflow["not_run"])
    report = run_rules_evaluation(ROOT, import_workflow=workflow)
    assert report["denominators"]["matcher_cases"] == 18
    assert report["denominators"]["unscored_workflow_cases"] == 1
    assert report["import_workflow"]["status"] == "passed"
    destination = ROOT / ".local" / "results" / "rules-evaluation.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

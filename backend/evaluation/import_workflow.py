"""SYN-005 duplicate policy through the real import, case, and hold services.

This result stays outside the rules-only matcher score. It does not relabel the
manifest when a documented operator choice is absent from the workflow.
"""

from django.core.management import call_command

from cases.models import Case, Hold
from cases.services import open_case, screen_inventory
from cases.workflow import decide_proposal
from inventory.models import InventoryItem
from inventory.services import ImportHasRowErrors, commit_import, create_import
from tests.t00 import T00_MAPPING, csv_bytes
from tests.t05 import ctx_for, pending_proposal

KEEP_NOT_RUN = (
    "No commit choice keeps SYN-005 as a second receipt with distinct provenance. "
    "The duplicate remains a preview error until its external_id changes. "
    "That confirmation was not demonstrated, and the manifest label was left unchanged."
)


def run_syn005_import_policy(tenant) -> dict:
    """Exercise preview, the explicit exclude decision, and replay against a hold."""
    call_command("load_cpsc_fixture", verbosity=0)
    operator = ctx_for(tenant, "syn005-operator@eval.test", operator=True)
    reviewer = ctx_for(tenant, "syn005-reviewer@eval.test", reviewer=True, verified=True)
    data = csv_bytes()
    staged = create_import(operator, file_name="syn-heater-batch-001.csv", data=data, mapping=T00_MAPPING)
    by_ref = {row["raw"]["row_ref"]: row for row in staged.rows}
    paths: list[str] = []
    failures: list[str] = []

    preview_error = by_ref["SYN-005"]["errors"][0] if by_ref["SYN-005"]["errors"] else ""
    if (
        staged.status == "previewed"
        and InventoryItem.objects.count() == 0
        and preview_error.startswith("Duplicate external_id '0004170'")
        and any("repeated on row 6" in warning for warning in by_ref["SYN-001"]["warnings"])
    ):
        paths.append(
            "create_import preview flags SYN-005 as a duplicate of external_id 0004170 "
            "and warns SYN-001; no inventory is written"
        )
    else:
        failures.append("Preview did not flag SYN-005 while leaving stock unchanged.")

    try:
        commit_import(
            operator,
            staged.id,
            expected_file_sha256=staged.file_sha256,
            expected_mapping_sha256=staged.mapping_sha256,
        )
    except ImportHasRowErrors:
        if InventoryItem.objects.count() == 0:
            paths.append(
                "commit_import without exclude_invalid_rows raises ImportHasRowErrors and writes no stock"
            )
        else:
            failures.append("Refused commit still wrote inventory.")
    else:
        failures.append("Commit without an explicit exclude decision was accepted.")

    summary = _commit(operator, staged, exclude=True)
    item = InventoryItem.objects.get(external_id="0004170")
    if (
        summary["items_created"] == 4
        and summary["replayed"] is False
        and [row["row_number"] for row in summary["excluded_rows"]] == [6]
        and item.current_revision.quantity == 4
        and InventoryItem.objects.count() == 4
    ):
        paths.append(
            "explicit exclude_invalid_rows=True commits four rows, excludes preview row 6, "
            "and leaves external_id 0004170 at quantity 4"
        )
    else:
        failures.append(
            f"Explicit exclude did not preserve quantity 4 (summary={summary}, "
            f"quantity={item.current_revision.quantity})."
        )

    outcome = next(row for row in screen_inventory(operator) if row.external_id == "0004170")
    case, created = open_case(operator, outcome.candidates[0].id, reason="Exact listed model")
    proposal, _evidence = pending_proposal(
        {"operator": operator, "reviewer": reviewer, "case": case}, quantity=4
    )
    case = Case.objects.get(pk=case.pk)
    decided = decide_proposal(
        reviewer,
        proposal.id,
        decision="approve",
        expected_version=case.version,
        proposal_digest=proposal.digest,
        reason="Evidence matches the notice.",
    )
    hold = decided["hold"]
    again, created_again = open_case(operator, outcome.candidates[0].id, reason="Clicked twice")
    if (
        created
        and not created_again
        and again.pk == case.pk
        and hold.quantity == 4
        and Hold.objects.count() == 1
    ):
        paths.append(
            "screen_inventory and open_case create one SYN-001 case; "
            "decide_proposal records one hold of quantity 4"
        )
    else:
        failures.append("Opening the case or recording the hold did not stay at one hold of quantity 4.")

    replay = _commit(operator, staged, exclude=True)
    second = create_import(operator, file_name="syn-heater-batch-001.csv", data=data, mapping=T00_MAPPING)
    again_summary = _commit(operator, second, exclude=True)
    hold.refresh_from_db()
    item.refresh_from_db()
    if (
        replay["replayed"] is True
        and again_summary["items_created"] == 0
        and again_summary["unchanged"] == 4
        and InventoryItem.objects.count() == 4
        and item.current_revision.quantity == 4
        and Case.objects.count() == 1
        and Hold.objects.count() == 1
        and hold.quantity == 4
    ):
        paths.append(
            "replaying the committed import, then committing the same file again, "
            "adds no inventory or case and leaves the held quantity at 4"
        )
    else:
        failures.append(
            "Replay changed inventory, cases, or held quantity "
            f"(replayed={replay.get('replayed')}, second={again_summary}, "
            f"items={InventoryItem.objects.count()}, cases={Case.objects.count()}, "
            f"holds={Hold.objects.count()}, quantity={item.current_revision.quantity}, "
            f"held={hold.quantity})."
        )

    return {
        "status": "failed" if failures else "passed",
        "row_ref": "SYN-005",
        "separate_from_matcher_score": True,
        "paths": paths,
        "not_run": [KEEP_NOT_RUN],
        "failures": failures,
        "observed": {
            "preview_status": staged.status,
            "excluded_row_numbers": [row["row_number"] for row in summary["excluded_rows"]],
            "inventory_quantity": item.current_revision.quantity,
            "inventory_items": InventoryItem.objects.count(),
            "cases": Case.objects.count(),
            "holds": Hold.objects.count(),
            "held_quantity": hold.quantity,
            "replayed": replay["replayed"],
        },
    }


def _commit(operator, staged, *, exclude: bool) -> dict:
    return commit_import(
        operator,
        staged.id,
        expected_file_sha256=staged.file_sha256,
        expected_mapping_sha256=staged.mapping_sha256,
        exclude_invalid_rows=exclude,
    )

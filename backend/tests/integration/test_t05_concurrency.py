"""Real concurrent transactions on PostgreSQL: separate threads, separate connections, committed data."""

import threading

import pytest
from django.db import connection

from audit.models import AuditEvent
from cases.models import Approval, Hold, Proposal
from cases.workflow import WorkflowConflict, add_evidence, decide_proposal
from tests.t05 import ctx_for, exact_case, pending_proposal, refreshed

pytestmark = pytest.mark.django_db(transaction=True)

RACERS = 4


def race(workers):
    """Start every worker at the same moment; collect each outcome."""
    barrier = threading.Barrier(len(workers))
    outcomes = [None] * len(workers)

    def run(index, work):
        try:
            barrier.wait(timeout=10)
            work()
            outcomes[index] = "ok"
        except WorkflowConflict as exc:
            outcomes[index] = exc.get_codes()
        except Exception as exc:  # Surface anything unexpected in the assertion message.
            outcomes[index] = f"error: {exc!r}"
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(i, w)) for i, w in enumerate(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    return outcomes


def test_simultaneous_approvals_create_exactly_one_hold(tenant_a):
    world = exact_case(tenant_a, verified=True)
    proposal, _ = pending_proposal(world)
    version = refreshed(world["case"]).version
    reviewers = [world["reviewer"]] + [
        ctx_for(tenant_a, f"rev{i}@a.test", verified=True, reviewer=True) for i in range(RACERS - 1)
    ]

    def approve_as(ctx):
        return lambda: decide_proposal(
            ctx,
            proposal.id,
            decision="approve",
            expected_version=version,
            proposal_digest=proposal.digest,
            reason="Concurrent approval",
        )

    outcomes = race([approve_as(ctx) for ctx in reviewers])

    assert sorted(outcomes) == ["ok"] + ["proposal_not_pending"] * (RACERS - 1), outcomes
    assert Hold.objects.filter(case=world["case"]).count() == 1
    assert Approval.objects.filter(proposal=proposal).count() == 1
    assert AuditEvent.objects.filter(action="hold.recorded").count() == 1
    assert refreshed(world["case"]).version == version + 1


def test_approval_waits_for_the_case_row_lock(tenant_a):
    """Proves serialization comes from the database lock, not from lucky timing."""
    from django.db import transaction

    from cases.models import Case

    world = exact_case(tenant_a, verified=True)
    proposal, _ = pending_proposal(world)
    version = refreshed(world["case"]).version
    finished = threading.Event()

    def approve():
        try:
            decide_proposal(
                world["reviewer"],
                proposal.id,
                decision="approve",
                expected_version=version,
                proposal_digest=proposal.digest,
                reason="Waits for the lock",
            )
        finally:
            finished.set()
            connection.close()

    with transaction.atomic():
        Case.objects.select_for_update().get(pk=world["case"].pk)
        worker = threading.Thread(target=approve)
        worker.start()
        assert not finished.wait(timeout=1.5), "approval ran while another transaction held the case lock"
    assert finished.wait(timeout=10)
    worker.join(timeout=5)
    assert Hold.objects.filter(case=world["case"]).count() == 1


def test_approval_racing_new_evidence_never_approves_stale_evidence(tenant_a):
    world = exact_case(tenant_a, verified=True)
    proposal, _ = pending_proposal(world)
    version = refreshed(world["case"]).version

    outcomes = race(
        [
            lambda: decide_proposal(
                world["reviewer"],
                proposal.id,
                decision="approve",
                expected_version=version,
                proposal_digest=proposal.digest,
                reason="Race",
            ),
            lambda: add_evidence(
                world["operator"],
                world["case"].id,
                text="New conflicting label reading.",
                origin="stock_check",
                expected_version=version,
            ),
        ]
    )

    proposal.refresh_from_db()
    hold_exists = Hold.objects.filter(case=world["case"]).exists()
    if proposal.status == Proposal.Status.APPROVED:
        # Approval won the lock: the evidence write then saw a newer version and was refused.
        assert outcomes == ["ok", "case_version_conflict"], outcomes
        assert hold_exists
    else:
        # Evidence won: the proposal was invalidated before the approval could run.
        assert proposal.status == Proposal.Status.INVALIDATED, outcomes
        assert outcomes == ["proposal_not_pending", "ok"], outcomes
        assert not hold_exists

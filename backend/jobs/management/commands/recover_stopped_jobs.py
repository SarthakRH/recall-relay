"""Offline restore only; never invoke while original or restored workers can run."""

import json

from django.core.management.base import BaseCommand, CommandError

from assistant.agent import reconcile_run
from assistant.models import AgentRun
from jobs.queue import recover_stopped_leases


class Command(BaseCommand):
    help = "Recover restored leases only after stopping/fencing original workers and pausing writers."

    def add_arguments(self, parser):
        parser.add_argument("--original-workers-stopped", action="store_true")

    def handle(self, *args, **opts):
        if not opts["original_workers_stopped"]:
            raise CommandError(
                "Stop/fence original workers and pause restored writers; then explicitly pass "
                "--original-workers-stopped. This flag is an operator attestation."
            )
        report = recover_stopped_leases(original_workers_stopped=True)
        # Include a previous interrupted recovery: terminal job changes commit before ledger locking.
        counts = {"abandoned": 0, "busy": 0, "not_active": 0, "live": 0}
        runs = AgentRun.objects.filter(
            job__last_error_code="restore_worker_lost", status__in=("queued", "running")
        ).values_list("pk", flat=True)
        for run_id in list(runs):
            counts[reconcile_run(run_id)] += 1
        report["assistant_runs"] = counts
        self.stdout.write(json.dumps(report))
        if counts["busy"] or counts["live"]:
            raise CommandError("Recovery incomplete; keep workers stopped and rerun reconciliation.")

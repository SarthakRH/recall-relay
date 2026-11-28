"""Bounded, explicit CPSC feed jobs (T09). Nothing here fetches unless `--run` is given.

  ingest_cpsc --once [--today D] [--run]   incremental refresh from the stored watermark
  ingest_cpsc --bootstrap FROM TO [--run]  first watermark from one range of <= 31 days
  ingest_cpsc --reconcile FROM TO [--max-batches N] [--run]
                                            historical coverage, one job per 31-day batch
  ingest_cpsc --status                      feed state as JSON

Every job is enqueued with a dedupe key, so repeating a command is a no-op while its job exists.
`--run` executes only CPSC feed jobs in this process (live HTTP); downstream jobs they enqueue,
such as T10 re-screening, are left queued. Failed jobs are retried with `retry_job`.
"""

import json
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from jobs import runner
from jobs.models import Job
from jobs.queue import enqueue
from recalls import feed, feed_jobs
from recalls.cpsc_staging import PlanError, plan_reconciliation
from recalls.feed_status import feed_status

MAX_RECONCILE_BATCHES = 12  # About one year of one-day windows per command; history needs many runs.


def _day(text):
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise CommandError(f"{text!r} is not YYYY-MM-DD") from exc


class Command(BaseCommand):
    help = "Enqueue (and optionally run) bounded CPSC feed jobs, or print feed status."

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--once", action="store_true", help="One incremental refresh.")
        mode.add_argument("--bootstrap", nargs=2, metavar=("FROM", "TO"))
        mode.add_argument("--reconcile", nargs=2, metavar=("FROM", "TO"))
        mode.add_argument("--status", action="store_true")
        parser.add_argument("--today", help="Incremental end day (default: today, UTC).")
        parser.add_argument("--max-batches", type=int, default=3)
        parser.add_argument("--run", action="store_true", help="Run the enqueued feed jobs here (live HTTP).")

    def handle(self, *args, **opts):
        if opts["status"]:
            self.stdout.write(json.dumps(feed_status(None), indent=2))
            return
        today = timezone.now().date()
        with transaction.atomic():
            if opts["once"]:
                day = _day(opts["today"]) if opts["today"] else today
                if feed.ensure_state().watermark is None:
                    raise CommandError("No watermark yet: run --bootstrap for a recent range first.")
                jobs = [
                    enqueue(
                        feed_jobs.REFRESH_KIND,
                        {"today": day.isoformat()},
                        dedupe_key=feed_jobs.refresh_dedupe_key(day),
                    )
                ]
            else:
                kind = feed_jobs.BOOTSTRAP_KIND if opts["bootstrap"] else feed_jobs.RECONCILE_KIND
                first, last = (_day(v) for v in (opts["bootstrap"] or opts["reconcile"]))
                if last > today:
                    raise CommandError(f"{last} is in the future.")
                limit = 1 if opts["bootstrap"] else opts["max_batches"]
                if not 1 <= limit <= MAX_RECONCILE_BATCHES:
                    raise CommandError(f"--max-batches must be 1..{MAX_RECONCILE_BATCHES}.")
                try:
                    plans = plan_reconciliation(first, last)
                except PlanError as exc:
                    raise CommandError(str(exc)) from exc
                if len(plans) > limit:
                    raise CommandError(
                        f"{len(plans)} batches of 31 days exceed the limit of {limit}; narrow the range"
                        + ("" if opts["bootstrap"] else " or raise --max-batches")
                        + "."
                    )
                jobs = [
                    enqueue(
                        kind,
                        {"first_day": p.days[0].isoformat(), "last_day": p.days[-1].isoformat()},
                        dedupe_key=feed_jobs.range_dedupe_key(kind, p.plan_id),
                    )
                    for p in plans
                ]
        outcomes = {}
        if opts["run"]:
            ids = {job.id for job, _ in jobs}
            for _ in range(len(ids)):
                step = runner.run_next("ingest_cpsc", kinds=feed_jobs.CPSC_KINDS)
                if step is None:
                    break
                outcomes[str(step[0])] = step[1]
        rows = []
        for job, created in jobs:
            job = Job.objects.get(pk=job.pk)
            rows.append(
                {
                    "job_id": str(job.id),
                    "kind": job.kind,
                    "created": created,
                    "status": job.status,
                    "attempts": job.attempts,
                    "last_error_code": job.last_error_code,
                    "result": job.result,
                    "ran": outcomes.get(str(job.id)),
                }
            )
        self.stdout.write(json.dumps(rows, indent=2))

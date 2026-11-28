"""Audited operator retry of a dead or cancelled job (CLI only at this local stage)."""

import json

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from accounts.models import User
from jobs.queue import NotRetryable, operator_retry


class Command(BaseCommand):
    help = "Requeue one dead or cancelled job for one more attempt, recording who and why."

    def add_arguments(self, parser):
        parser.add_argument("job_id")
        parser.add_argument("--actor", required=True, help="Email of an active staff user.")
        parser.add_argument("--reason", required=True)

    def handle(self, *args, **opts):
        actor = User.objects.filter(email__iexact=opts["actor"], is_active=True, is_staff=True).first()
        if actor is None:
            raise CommandError("The actor must be an active staff user.")
        try:
            job = operator_retry(opts["job_id"], actor=actor, reason=opts["reason"])
        except (NotRetryable, ValidationError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        record = {
            "job_id": str(job.id),
            "status": job.status,
            "attempts": job.attempts,
            "max_attempts": job.max_attempts,
        }
        self.stdout.write(json.dumps(record))

"""Report, and only with --execute delete, photo objects eligible under T08 retention rules."""

import json

from django.core.management.base import BaseCommand, CommandError
from django.utils.dateparse import parse_datetime

from cases import photo_cleanup, photo_views


class Command(BaseCommand):
    help = "Dry run by default: list photo quarantine/orphan objects and why each is kept or eligible."

    def add_arguments(self, parser):
        parser.add_argument("--execute", action="store_true", help="Delete re-confirmed eligible objects.")
        parser.add_argument(
            "--backups-taken-after",
            help="ISO time before which no retained database backup was taken (operator assertion). "
            "Without it, failed-upload originals are retained.",
        )

    def handle(self, *args, **opts):
        horizon = None
        if opts["backups_taken_after"]:
            horizon = parse_datetime(opts["backups_taken_after"])
            if horizon is None or horizon.tzinfo is None:
                raise CommandError("--backups-taken-after must be an ISO datetime with a timezone.")
        quarantine, evidence = photo_views.get_quarantine_storage(), photo_views.get_photo_storage()
        decisions = photo_cleanup.plan(quarantine=quarantine, evidence=evidence, backups_taken_after=horizon)
        if opts["execute"]:
            photo_cleanup.execute(
                decisions, quarantine=quarantine, evidence=evidence, backups_taken_after=horizon
            )
        report = photo_cleanup.summary(decisions)
        report["mode"] = "execute" if opts["execute"] else "dry_run"
        self.stdout.write(json.dumps(report, sort_keys=True))

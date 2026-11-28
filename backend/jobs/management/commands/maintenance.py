import json

from django.core.management.base import BaseCommand, CommandError

from jobs.maintenance import run_once


class Command(BaseCommand):
    help = "Reclaim expired leases, expire sessions, check schedules and print a health summary."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **opts):
        if not opts["once"]:
            raise CommandError("Only --once is supported; the worker runs the hourly schedule.")
        self.stdout.write(json.dumps(run_once(), indent=2, default=str))

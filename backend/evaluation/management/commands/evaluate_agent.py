"""Score the development rules suite. Assistant reasoning comparison is not run.

`--assistant orchestration` drives the real T12 API, T06 job and orchestrator
with deterministic fake model replies. It does not simulate a successful assistant.
"""

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from evaluation.manifests import ManifestError
from evaluation.runner import format_report, run_rules_evaluation


class Command(BaseCommand):
    help = "Score development fixtures. Orchestration uses the real assistant path and fake replies."

    def add_arguments(self, parser):
        parser.add_argument("--suite", default="development")
        parser.add_argument(
            "--json-out",
            default="",
            help="Machine-readable report path. Defaults to .local/results/rules-evaluation.json.",
        )
        parser.add_argument(
            "--assistant",
            default="none",
            help="none, or orchestration. Any simulated assistant is refused.",
        )

    def handle(self, *args, **options):
        mode = options["assistant"]
        if mode not in {"none", "orchestration"}:
            raise CommandError(
                "Assistant comparison is NOT RUN. This command will not simulate an assistant."
            )
        orchestration = None
        if mode == "orchestration":
            from evaluation.orchestration import run_assistant_orchestration

            orchestration = run_assistant_orchestration()
        root = Path(settings.REPO_ROOT)
        try:
            report = run_rules_evaluation(root, suite=options["suite"], assistant_orchestration=orchestration)
        except ManifestError as exc:
            raise CommandError(str(exc)) from exc
        destination = (
            Path(options["json_out"])
            if options["json_out"]
            else root / ".local" / "results" / "rules-evaluation.json"
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        self.stdout.write(format_report(report))
        self.stdout.write(f"JSON: {destination}")
        counts = report["denominators"]
        orchestration_failed = report["assistant_orchestration"]["status"] == "failed"
        if (
            counts["matcher_failed"]
            or counts["rejected_inputs_failed"]
            or counts["critical_safety_failures"]
            or orchestration_failed
        ):
            raise CommandError("Rules evaluation failed.")

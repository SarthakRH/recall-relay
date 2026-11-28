"""Load a saved public CPSC notice from the evaluation manifest after verifying its hash.

This is a fixture adapter, not live monitoring (T09 adds feed ingestion).
"""

import hashlib
import json
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from recalls.services import InvalidRecallPayload, ingest_cpsc_payload

DEFAULT_MANIFEST = "evaluation/manifests/t00-fixtures.json"


class Command(BaseCommand):
    help = "Verify and load a public CPSC fixture listed in an evaluation manifest."

    def add_arguments(self, parser):
        parser.add_argument(
            "--manifest", default=DEFAULT_MANIFEST, help="Path relative to the repository root."
        )
        parser.add_argument("--fixture-id", default="PUB-CPSC-25036")

    def handle(self, *args, **options):
        root = Path(settings.REPO_ROOT)
        manifest = json.loads((root / options["manifest"]).read_text(encoding="utf-8"))
        entry = next(
            (f for f in manifest["public_fixtures"] if f["fixture_id"] == options["fixture_id"]), None
        )
        if entry is None:
            raise CommandError(f"Fixture {options['fixture_id']} is not in the manifest.")

        raw = (root / entry["path"]).read_bytes()
        digest = hashlib.sha256(raw).hexdigest().upper()
        if digest != entry["sha256"].upper() or len(raw) != entry["bytes"]:
            raise CommandError(
                f"Fixture hash or size does not match the manifest (got {digest}, {len(raw)} bytes)."
            )

        try:
            summary = ingest_cpsc_payload(
                raw,
                source_url=entry["retrieval_url"],
                retrieved_at=datetime.fromisoformat(entry["retrieved_at_utc"].replace("Z", "+00:00")),
                payload_label=f"{entry['fixture_id']} ({entry['path']})",
            )
        except InvalidRecallPayload as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Verified {entry['fixture_id']} (sha256 {digest}). {summary}"))

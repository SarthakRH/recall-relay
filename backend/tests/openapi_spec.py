"""Load docs/openapi.yaml once for contract tests."""

import yaml

from tests.t00 import REPO_ROOT

SPEC = yaml.safe_load((REPO_ROOT / "docs/openapi.yaml").read_text(encoding="utf-8"))


def schema(name: str) -> dict:
    """A component schema made self-contained so jsonschema can resolve #/components references."""
    return {**SPEC["components"]["schemas"][name], "components": SPEC["components"]}

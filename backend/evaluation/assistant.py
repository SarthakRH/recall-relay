"""Boundary for a future assistant comparison.

The rules runner reports this boundary as not run. It does not call a model,
and a stub that invents assistant output is not an evaluation.
"""

from collections.abc import Mapping
from typing import Protocol


class AssistantAdapter(Protocol):
    """Future comparison against the same case, notice and rules result."""

    runner_id: str

    def compare(self, case: Mapping, rules_result: Mapping) -> Mapping:
        """Return a comparison for one case. Implementations must not be silent stubs."""


def not_run_report() -> dict:
    return {
        "status": "NOT RUN",
        "runner": None,
        "reason": "No assistant adapter is bound. A simulated assistant is not an evaluation.",
        "comparisons": [],
    }

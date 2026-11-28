"""Local exercise must refuse recovery while any owned writer is running."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize("code,running", [(0, "worker-source\n"), (0, "worker-restore\n"), (1, "")])
def test_exercise_refuses_to_attest_when_workers_are_running_or_inspection_fails(code, running):
    module = load_exercise()
    module.compose = Mock(return_value=SimpleNamespace(returncode=code, stdout=running))
    module.record = Mock()
    assert module.recover_restored_leases() is False
    assert module.compose.call_count == 1  # Never calls the recovery command.


def load_exercise():
    path = Path(__file__).resolve().parents[3] / "ops/t17_recovery_exercise.py"
    spec = importlib.util.spec_from_file_location("recovery_exercise", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("exit_code", [0, 1])
def test_exercise_attests_only_after_stopped_check_and_propagates_recovery_failure(exit_code):
    module = load_exercise()
    module.compose = Mock(
        side_effect=[
            SimpleNamespace(returncode=0, stdout=""),
            SimpleNamespace(returncode=exit_code, stdout=""),
        ]
    )
    module.record = Mock()
    assert module.recover_restored_leases() is (exit_code == 0)
    assert module.compose.call_args.args == (
        "run",
        "--rm",
        "-T",
        "--no-deps",
        "--entrypoint",
        "python",
        "api-restore",
        "manage.py",
        "recover_stopped_jobs",
        "--original-workers-stopped",
    )

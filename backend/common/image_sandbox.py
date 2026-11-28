"""Run `prepare_evidence_image` in a separate, resource-limited process (T08).

The worker gets no Django settings, secrets or inherited environment: only the raw bytes on stdin
and its memory limit as an argument. It is killed when the wall-clock timeout passes. Its memory
limit is applied by the child itself before it reads the bytes (`common.image_worker`); if that is
impossible on this platform, the result is `resource_limit_unavailable` and nothing is decoded.
"""

import os
import subprocess
import sys
from pathlib import Path

from common import image_worker
from common.storage import MAX_OBJECT_BYTES

DECODE_TIMEOUT_SECONDS = 20.0
DECODE_MEMORY_BYTES = 768 * 1024 * 1024
_BACKEND_DIR = Path(__file__).resolve().parent.parent

_EXIT_CODES = {
    image_worker.EXIT_INVALID_IMAGE: "invalid_image",
    image_worker.EXIT_NO_LIMIT: "resource_limit_unavailable",
    image_worker.EXIT_MEMORY: "memory_limit_exceeded",
    image_worker.EXIT_INPUT: "input_too_large",
}


class SandboxRejected(Exception):
    """The image was not prepared. `code` says why; no derivative exists."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _child_environment() -> dict:
    env = {}
    if sys.platform == "win32":  # Needed by the Windows runtime; carries no application secrets.
        for name in ("SYSTEMROOT", "SystemRoot"):
            if name in os.environ:
                env[name] = os.environ[name]
                break
    return env


def prepare_in_sandbox(
    data: bytes, *, timeout: float = DECODE_TIMEOUT_SECONDS, memory_bytes: int = DECODE_MEMORY_BYTES
) -> bytes:
    """Return the sanitized derivative, or raise SandboxRejected. Never decodes in this process."""
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_OBJECT_BYTES:
        raise SandboxRejected("input_too_large")
    command = [sys.executable, "-E", "-s", "-m", "common.image_worker", str(int(memory_bytes))]
    try:
        completed = subprocess.run(
            command,
            input=data,
            capture_output=True,
            timeout=timeout,
            cwd=_BACKEND_DIR,
            env=_child_environment(),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:  # subprocess.run has already killed the child.
        raise SandboxRejected("decode_timeout") from exc
    except OSError as exc:
        raise SandboxRejected("worker_unavailable") from exc
    if completed.returncode != image_worker.EXIT_OK:
        raise SandboxRejected(_EXIT_CODES.get(completed.returncode, "decode_crashed"))
    prepared = completed.stdout
    if not 0 < len(prepared) <= MAX_OBJECT_BYTES:
        raise SandboxRejected("invalid_output")
    return prepared

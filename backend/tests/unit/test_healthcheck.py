"""Unit tests for container healthcheck.py (API and Worker roles).

Liveness cases use an owned child process, never the test runner's own PID.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

import healthcheck
from healthcheck import check_api, check_worker, main, pid_alive


def _sleeping_child():
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])


class TestHealthcheck(unittest.TestCase):
    def setUp(self):
        self.child = _sleeping_child()

    def tearDown(self):
        if self.child.poll() is None:
            self.child.kill()
        self.child.wait(timeout=10)

    def _check_with_heartbeat(self, check=check_worker, env=None, **overrides):
        payload = {
            "timestamp": time.time(),
            "pid": self.child.pid,
            "worker": "test-worker",
            "threads": ["slot0"],
            "slots_silence_seconds": {"slot0": 0.5},
            "status": "healthy",
        }
        payload.update(overrides)
        with tempfile.NamedTemporaryFile("w+", delete=False) as f:
            hb_path = f.name
            json.dump(payload, f)
        try:
            with patch.dict(os.environ, {"WORKER_HEARTBEAT_FILE": hb_path, **(env or {})}):
                return check()
        finally:
            os.remove(hb_path)

    def test_api_health_success(self):
        mock_resp = MagicMock()
        mock_resp.getcode.return_value = 200
        mock_resp.__enter__.return_value = mock_resp
        with patch("urllib.request.urlopen", return_value=mock_resp):
            self.assertEqual(check_api(), 0)

    def test_api_health_failure(self):
        mock_resp = MagicMock()
        mock_resp.getcode.return_value = 500
        mock_resp.__enter__.return_value = mock_resp
        with patch("urllib.request.urlopen", return_value=mock_resp):
            self.assertEqual(check_api(), 1)

    def test_api_health_exception(self):
        with patch("urllib.request.urlopen", side_effect=OSError("connection refused")):
            self.assertEqual(check_api(), 1)

    def test_worker_health_missing_file(self):
        with patch.dict(os.environ, {"WORKER_HEARTBEAT_FILE": "/nonexistent/hb_path"}):
            self.assertEqual(check_worker(), 1)

    def test_pid_alive_reports_owned_child_without_terminating_it(self):
        self.assertTrue(pid_alive(self.child.pid))
        self.assertTrue(pid_alive(self.child.pid))
        self.assertIsNone(self.child.poll(), "liveness probe must not terminate the probed process")

    def test_pid_alive_reports_exited_child_as_dead(self):
        self.child.kill()
        self.child.wait(timeout=10)
        self.assertFalse(pid_alive(self.child.pid))

    def test_pid_alive_rejects_non_positive_pid(self):
        self.assertFalse(pid_alive(0))
        self.assertFalse(pid_alive(-1))

    def test_posix_probe_uses_signal_zero_and_fails_closed(self):
        with patch.object(healthcheck, "_WINDOWS", False):
            with patch("healthcheck.os.kill") as kill:
                self.assertTrue(pid_alive(1234))
                kill.assert_called_once_with(1234, 0)
            with patch("healthcheck.os.kill", side_effect=PermissionError("EPERM")):
                self.assertFalse(pid_alive(1234))
            with patch("healthcheck.os.kill", side_effect=ProcessLookupError("ESRCH")):
                self.assertFalse(pid_alive(1234))

    def test_worker_health_fresh_and_healthy(self):
        self.assertEqual(self._check_with_heartbeat(threads=["slot0", "scheduler"]), 0)
        self.assertIsNone(self.child.poll())

    def test_worker_health_stale_timestamp(self):
        self.assertEqual(self._check_with_heartbeat(timestamp=time.time() - 25.0), 1)

    def test_worker_health_dead_pid(self):
        self.child.kill()
        self.child.wait(timeout=10)
        self.assertEqual(self._check_with_heartbeat(), 1)

    def test_worker_health_stuck_status(self):
        self.assertEqual(self._check_with_heartbeat(status="stuck"), 1)

    def test_worker_health_stale_slot_silence(self):
        self.assertEqual(self._check_with_heartbeat(slots_silence_seconds={"slot0": 55.0}), 1)

    def test_worker_health_respects_configured_lease_heartbeat_interval(self):
        self.assertEqual(
            self._check_with_heartbeat(slot_stale_seconds=90, slots_silence_seconds={"slot0": 50}), 0
        )
        self.assertEqual(
            self._check_with_heartbeat(slot_stale_seconds=90, slots_silence_seconds={"slot0": 95}), 1
        )

    def test_worker_health_missing_slot_activity_fails_closed(self):
        self.assertEqual(self._check_with_heartbeat(slots_silence_seconds={}), 1)

    def test_worker_health_no_threads(self):
        self.assertEqual(self._check_with_heartbeat(threads=[]), 1)

    def test_main_routing(self):
        with patch.dict(os.environ, {"PROCESS_ROLE": "migrate"}):
            self.assertEqual(main(), 0)
        self.assertEqual(
            self._check_with_heartbeat(
                check=main, env={"PROCESS_ROLE": "worker"}, slots_silence_seconds={"slot0": 0.1}
            ),
            0,
        )


if __name__ == "__main__":
    unittest.main()

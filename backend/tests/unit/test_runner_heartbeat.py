"""Only successful fenced renewals count as slot activity, not timer ticks."""

from unittest.mock import Mock, patch

import pytest

from jobs.runner import Heartbeat


@pytest.mark.parametrize("renewal", [True, False, RuntimeError("DB unavailable")])
def test_slot_progress_requires_successful_lease_renewal(renewal):
    callback = Mock()
    lease = Mock()
    heartbeat = Heartbeat(lease, 1, on_heartbeat=callback)
    heartbeat._halt.wait = Mock(side_effect=[False, True])
    with (
        patch("jobs.runner.queue.backend_pid", return_value=123),
        patch("jobs.runner.queue.extend", side_effect=[renewal]),
        patch("jobs.runner.connection.close"),
    ):
        heartbeat.run()
    assert callback.call_count == int(renewal is True)
    assert heartbeat.renewals == int(renewal is True)

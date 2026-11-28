"""T06: the real `manage.py worker` process: graceful shutdown, hard kill, restart and reclaim."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from django.db import connection
from django.utils import timezone

import healthcheck
from jobs import queue
from jobs.models import Job, JobEvent

pytestmark = pytest.mark.django_db(transaction=True)
BACKEND = Path(__file__).resolve().parents[2]


def start_worker(*args):
    env = {**os.environ, "DB_NAME": connection.settings_dict["NAME"], "PYTHONUNBUFFERED": "1"}
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    return subprocess.Popen(
        [sys.executable, "manage.py", "worker", "--no-scheduler", "--poll-seconds", "0.2", *args],
        cwd=BACKEND,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=flags,
    )


def wait_for(predicate, timeout=30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return False


def status(job):
    return Job.objects.get(pk=job.pk).status


def log_records(output):
    return [json.loads(line) for line in output.splitlines() if line.startswith("{")]


def graceful_stop(proc):
    proc.send_signal(signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGTERM)


def test_concurrency_two_runs_jobs_and_graceful_shutdown_releases_the_running_job():
    quick = [queue.enqueue("synthetic.sleep", {"seconds": 0.2, "marker": i})[0] for i in range(4)]
    long_job = queue.enqueue("synthetic.sleep", {"seconds": 60, "interruptible": True}, priority=-1)[0]
    proc = start_worker("--concurrency", "2")
    try:
        assert wait_for(lambda: all(status(j) == "succeeded" for j in quick))
        assert wait_for(lambda: status(long_job) == "leased")
        graceful_stop(proc)
        output, _ = proc.communicate(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, output
    records = log_records(output)
    assert records[0]["event"] == "worker_started" and records[0]["concurrency"] == 2
    assert {r["worker"].rsplit("/", 1)[1] for r in records if r["event"] == "job"} <= {"slot0", "slot1"}
    stopped = records[-1]
    assert stopped["event"] == "worker_stopped" and stopped["unfinished_threads"] == []
    assert stopped["stats"].get("succeeded") == 4 and stopped["stats"].get("released") == 1
    released = Job.objects.get(pk=long_job.pk)
    assert (released.status, released.attempts, released.lease_token) == ("queued", 1, None)
    assert list(JobEvent.objects.filter(job=released).values_list("kind", flat=True)) == [
        "enqueued",
        "leased",
        "released",
    ]


def test_hard_killed_worker_leaves_a_lease_that_a_restarted_worker_reclaims_and_finishes_once():
    job = queue.enqueue("synthetic.sleep", {"seconds": 3, "interruptible": False, "marker": "drill"})[0]
    first = start_worker("--concurrency", "1", "--lease-seconds", "2", "--heartbeat-seconds", "0.5")
    try:
        assert wait_for(lambda: status(job) == "leased")
        time.sleep(0.8)  # Mid-job, with at least one heartbeat renewal.
        first.kill()  # No graceful shutdown: the lease is left behind.
        first.communicate(timeout=10)
    finally:
        if first.poll() is None:
            first.kill()
    orphan = Job.objects.get(pk=job.pk)
    assert (orphan.status, orphan.attempts, orphan.result) == ("leased", 1, None)
    # The restarted worker can only reclaim once the orphaned lease has expired.
    assert wait_for(lambda: Job.objects.get(pk=job.pk).lease_expires_at < timezone.now(), timeout=10)

    second = start_worker(
        "--concurrency", "1", "--lease-seconds", "2", "--heartbeat-seconds", "0.5", "--exit-when-idle"
    )
    output, _ = second.communicate(timeout=60)
    assert second.returncode == 0, output
    done = Job.objects.get(pk=job.pk)
    assert (done.status, done.attempts) == ("succeeded", 2)
    assert done.result["marker"] == "drill" and done.result["attempt"] == 2
    kinds = list(JobEvent.objects.filter(job=done).values_list("kind", flat=True))
    assert kinds == ["enqueued", "leased", "lease_expired", "leased", "succeeded"]
    assert kinds.count("succeeded") == 1


def start_scheduling_worker():
    env = {**os.environ, "DB_NAME": connection.settings_dict["NAME"], "PYTHONUNBUFFERED": "1"}
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    return subprocess.Popen(
        [
            sys.executable,
            "manage.py",
            "worker",
            "--concurrency",
            "1",
            "--tick-seconds",
            "0.3",
            "--poll-seconds",
            "0.2",
        ],
        cwd=BACKEND,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=flags,
    )


def test_two_workers_elect_one_scheduler_leader_and_restart_does_not_duplicate_the_slot():
    workers = [start_scheduling_worker(), start_scheduling_worker()]
    try:
        assert wait_for(lambda: Job.objects.filter(schedule_name="maintenance").exists())
        time.sleep(1.5)  # Several ticks from whichever process leads.
        for proc in workers:
            graceful_stop(proc)
        outputs = [proc.communicate(timeout=30)[0] for proc in workers]
    finally:
        for proc in workers:
            if proc.poll() is None:
                proc.kill()
    assert [p.returncode for p in workers] == [0, 0], outputs
    leaders = [r for out in outputs for r in log_records(out) if r["event"] == "scheduler_leader"]
    assert len(leaders) == 1
    assert Job.objects.filter(schedule_name="maintenance").count() == 1

    restarted = start_scheduling_worker()
    try:
        assert wait_for(lambda: "scheduler_leader" in (restarted.stdout.readline() or ""), timeout=20)
        time.sleep(1.0)
        graceful_stop(restarted)
        restarted.communicate(timeout=30)
    finally:
        if restarted.poll() is None:
            restarted.kill()
    assert Job.objects.filter(schedule_name="maintenance").count() == 1  # Same slot: no duplicate.


def test_long_running_job_with_current_lease_heartbeats_stays_healthy(tmp_path, monkeypatch):
    """Cross the original 45s false-stuck threshold with a real job and real renewals."""
    heartbeat_file = tmp_path / "long-job-heartbeat.json"
    job = queue.enqueue("synthetic.sleep", {"seconds": 70, "interruptible": True})[0]
    proc = start_worker(
        "--concurrency", "1", "--heartbeat-seconds", "0.5", "--heartbeat-file", str(heartbeat_file)
    )
    try:
        assert wait_for(lambda: status(job) == "leased")
        deadline = time.monotonic() + 46
        while time.monotonic() < deadline:
            assert proc.poll() is None
            time.sleep(0.1)
        assert status(job) == "leased"  # No between-job progress can explain a fresh slot.
        lease = Job.objects.get(pk=job.pk)
        assert lease.lease_expires_at > timezone.now()
        monkeypatch.setenv("WORKER_HEARTBEAT_FILE", str(heartbeat_file))
        assert healthcheck.check_worker() == 0
        data = json.loads(heartbeat_file.read_text())
        assert data["slots_silence_seconds"]["slot0"] < 5
        graceful_stop(proc)
        output, _ = proc.communicate(timeout=30)
        assert proc.returncode == 0, output
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.communicate(timeout=10)

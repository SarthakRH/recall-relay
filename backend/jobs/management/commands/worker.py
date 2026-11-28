"""`manage.py worker --concurrency 2`: bounded job slots plus a leader-elected scheduler (§6.5).

Shutdown (SIGINT, SIGTERM, or CTRL_BREAK on Windows): stop claiming, let each slot finish or
release its current job, release scheduler leadership, then exit. A hard kill leaves leases to
expire; the next worker reclaims them.

Failures: a database connection error is retried with backoff. Any other error, a connection
outage longer than --max-db-outage-seconds, or a slot or scheduler thread ending while the worker
is not stopping, shuts the worker down the same graceful way and exits with EXIT_FATAL, so a
supervisor sees the failure instead of a live process that does no work.
"""

import json
import os
import random
import signal
import socket
import sys
import threading
import time
import traceback
import uuid

from django.core.management.base import BaseCommand
from django.db import InterfaceError, OperationalError, close_old_connections, connection

from jobs import queue, runner, scheduler

TRANSIENT_DB_ERRORS = (OperationalError, InterfaceError)
EXIT_STUCK = 3  # Threads still running after the shutdown grace period.
EXIT_FATAL = 4  # A permanent error, a sustained database outage, or a lost thread.
MAX_BACKOFF_SECONDS = 30.0
# SQLSTATE classes whose primary message names schema objects or connection state, not row data.
_SAFE_MESSAGE_CLASSES = ("08", "28", "3D", "3F", "42", "53", "57")


def describe_error(exc: BaseException) -> dict:
    """Diagnostics without job payloads or SQL parameters: class, SQLSTATE and code locations."""
    info: dict = {"error": type(exc).__name__}
    cause = exc.__cause__ or exc  # Django wraps the driver error; the driver carries the SQLSTATE.
    sqlstate = getattr(cause, "sqlstate", None)
    if sqlstate:
        info["sqlstate"] = sqlstate
        primary = getattr(getattr(cause, "diag", None), "message_primary", None)
        if primary and sqlstate[:2] in _SAFE_MESSAGE_CLASSES:
            info["detail"] = primary[:200]
    frames = traceback.extract_tb(exc.__traceback__)[-4:]
    info["where"] = [f"{os.path.basename(f.filename)}:{f.lineno}:{f.name}" for f in frames]
    return info


class Backoff:
    """Consecutive transient failures of one loop. `failed()` returns the wait, or None once the
    outage has lasted max_outage seconds."""

    def __init__(self, base: float, max_outage: float):
        self.base = base
        self.max_outage = max_outage
        self.failures = 0
        self.since: float | None = None

    def failed(self) -> float | None:
        now = time.monotonic()
        if self.since is None:
            self.since = now
        self.failures += 1
        remaining = self.max_outage - (now - self.since)
        if remaining <= 0:
            return None
        delay = min(MAX_BACKOFF_SECONDS, self.base * 2 ** (self.failures - 1)) * random.uniform(0.8, 1.2)
        return min(delay, remaining)  # The last retry lands at the deadline.

    def ok(self) -> None:
        self.failures = 0
        self.since = None


class Command(BaseCommand):
    help = "Run job slots and the scheduler until stopped."

    def add_arguments(self, parser):
        parser.add_argument("--concurrency", type=int, default=2)
        parser.add_argument("--lease-seconds", type=int, default=queue.LEASE_SECONDS)
        parser.add_argument("--heartbeat-seconds", type=float, default=queue.HEARTBEAT_SECONDS)
        parser.add_argument("--poll-seconds", type=float, default=2.0)
        parser.add_argument("--tick-seconds", type=float, default=30.0)
        parser.add_argument("--no-scheduler", action="store_true")
        parser.add_argument("--exit-when-idle", action="store_true", help="Exit once no job is ready.")
        parser.add_argument("--shutdown-grace-seconds", type=float, default=30.0)
        parser.add_argument("--name", default="")
        parser.add_argument(
            "--max-db-outage-seconds",
            type=float,
            default=120.0,
            help="Exit with an error once database connection errors have lasted this long.",
        )
        parser.add_argument(
            "--heartbeat-file",
            default=os.environ.get("WORKER_HEARTBEAT_FILE", ""),
            help="Path to write atomic worker process heartbeat file for health probes.",
        )

    def handle(self, *args, **opts):
        if not 1 <= opts["concurrency"] <= 8:
            raise SystemExit("--concurrency must be between 1 and 8")
        if not 0 < opts["heartbeat_seconds"] < opts["lease_seconds"]:
            raise SystemExit("--heartbeat-seconds must be positive and shorter than --lease-seconds")
        for option in ("poll_seconds", "tick_seconds", "max_db_outage_seconds"):
            if not opts[option] > 0:
                raise SystemExit(f"--{option.replace('_', '-')} must be positive")
        name = opts["name"] or f"{socket.gethostname()}:{uuid.uuid4().hex[:6]}"
        hb_file = opts.get("heartbeat_file") or os.environ.get("WORKER_HEARTBEAT_FILE", "")
        stop = threading.Event()
        stats: dict[str, int] = {}
        lock = threading.Lock()
        idle_slots: set[int] = set()
        slot_progress: dict[int, float] = {i: time.monotonic() for i in range(opts["concurrency"])}
        failure: dict = {}  # The first fatal cause; set once, read after shutdown.

        def request_stop(signum, frame):
            stop.set()

        for sig in ("SIGINT", "SIGTERM", "SIGBREAK"):
            if hasattr(signal, sig):
                signal.signal(getattr(signal, sig), request_stop)

        def fail_worker(reason: str, thread: str, exc: BaseException | None = None):
            with lock:
                if not failure:
                    failure.update(
                        {"reason": reason, "thread": thread, **(describe_error(exc) if exc else {})}
                    )
            stop.set()  # Every slot finishes or releases its job, as on a signal.

        def required(target, thread_name):
            """A slot or the scheduler. Its loss must stop the worker, never leave it half alive."""

            def run(*args):
                try:
                    target(*args)
                except BaseException as exc:
                    fail_worker("fatal_error", thread_name, exc)
                    return
                if not stop.is_set():
                    fail_worker("thread_exited", thread_name)

            return run

        def mark_slot_progress(index):
            # Renewals come from the runner only after a successful fenced DB heartbeat.
            with lock:
                slot_progress[index] = time.monotonic()

        def slot(index):
            worker = f"{name}/slot{index}"
            backoff = Backoff(opts["poll_seconds"], opts["max_db_outage_seconds"])
            try:
                while not stop.is_set():
                    mark_slot_progress(index)
                    close_old_connections()  # Drop broken or expired connections between jobs.
                    try:
                        step = runner.run_next(
                            worker,
                            lease_seconds=opts["lease_seconds"],
                            heartbeat_seconds=opts["heartbeat_seconds"],
                            stop_event=stop,
                            on_heartbeat=lambda: mark_slot_progress(index),
                        )
                    except TRANSIENT_DB_ERRORS as exc:
                        # Connection loss: any lease this slot held expires and is reclaimed.
                        connection.close()
                        delay = backoff.failed()
                        self._log(
                            {
                                "event": "slot_error",
                                "worker": worker,
                                "consecutive": backoff.failures,
                                **describe_error(exc),
                            }
                        )
                        if delay is None:
                            fail_worker("db_outage", f"slot{index}", exc)
                            break
                        stop.wait(delay)
                        continue
                    backoff.ok()  # Other errors propagate to `required` and stop the worker.
                    if step is not None:
                        mark_slot_progress(index)
                        idle_slots.discard(index)
                        with lock:
                            stats[step[1]] = stats.get(step[1], 0) + 1
                        self._log(
                            {"event": "job", "worker": worker, "job_id": str(step[0]), "outcome": step[1]}
                        )
                        continue
                    idle_slots.add(index)
                    if opts["exit_when_idle"] and len(idle_slots) == opts["concurrency"]:
                        stop.set()
                        break
                    # Idle poll with jitter; an in-process enqueue wakes the slot early.
                    queue._wake.wait(opts["poll_seconds"] * random.uniform(0.8, 1.2))
                    queue._wake.clear()
            finally:
                connection.close()

        def scheduler_loop():
            leader = False
            backoff = Backoff(opts["poll_seconds"], opts["max_db_outage_seconds"])
            try:
                while not stop.is_set():
                    try:
                        if not leader:
                            leader = scheduler.try_become_leader()
                            if leader:
                                self._log({"event": "scheduler_leader", "worker": name})
                        if leader:
                            for row in scheduler.tick():
                                if row["created"]:
                                    self._log({"event": "scheduled", **row})
                    except TRANSIENT_DB_ERRORS as exc:
                        # Closing the session drops the advisory lock, so leadership is re-contested.
                        connection.close()
                        leader = False
                        delay = backoff.failed()
                        self._log(
                            {
                                "event": "scheduler_error",
                                "worker": name,
                                "consecutive": backoff.failures,
                                **describe_error(exc),
                            }
                        )
                        if delay is None:
                            fail_worker("db_outage", "scheduler", exc)
                            break
                        stop.wait(delay)
                        continue
                    backoff.ok()
                    stop.wait(opts["tick_seconds"])
            finally:
                if leader:
                    try:
                        scheduler.release_leadership()
                        self._log({"event": "scheduler_released", "worker": name})
                    except Exception:
                        connection.close()  # Ending the session releases the lock; keep the first error.
                else:
                    connection.close()

        threads = [
            threading.Thread(target=required(slot, f"slot{i}"), args=(i,), name=f"slot{i}")
            for i in range(opts["concurrency"])
        ]
        if not opts["no_scheduler"]:
            threads.append(threading.Thread(target=required(scheduler_loop, "scheduler"), name="scheduler"))
        self._log({"event": "worker_started", "worker": name, "concurrency": opts["concurrency"]})
        for thread in threads:
            thread.start()
        last_hb = 0.0
        while not stop.is_set():
            lost = [t.name for t in threads if not t.is_alive()]
            if lost and not stop.is_set():
                fail_worker("thread_exited", lost[0])  # Backstop; `required` normally records why.
                break
            now = time.time()
            if hb_file and (now - last_hb >= 1.0):
                last_hb = now
                try:
                    with lock:
                        slots_silence = {
                            f"slot{k}": round(time.monotonic() - v, 3) for k, v in slot_progress.items()
                        }
                    max_silence = max(slots_silence.values()) if slots_silence else 0.0
                    slot_stale_seconds = max(45.0, opts["heartbeat_seconds"] * 3)
                    is_stuck = max_silence > slot_stale_seconds
                    payload = {
                        "timestamp": now,
                        "pid": os.getpid(),
                        "worker": name,
                        "threads": [t.name for t in threads if t.is_alive()],
                        "slots_silence_seconds": slots_silence,
                        "slot_stale_seconds": slot_stale_seconds,
                        "status": "stuck" if is_stuck else "healthy",
                    }
                    tmp_hb = f"{hb_file}.tmp.{os.getpid()}"
                    with open(tmp_hb, "w") as f:
                        json.dump(payload, f)
                    os.replace(tmp_hb, hb_file)
                except Exception:
                    pass
            time.sleep(0.2)
        self._log({"event": "worker_stopping", "worker": name, "failure": failure or None})
        deadline = time.monotonic() + opts["shutdown_grace_seconds"]
        for thread in threads:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        stuck = [t.name for t in threads if t.is_alive()]
        if hb_file:
            try:
                if os.path.exists(hb_file):
                    os.remove(hb_file)
            except Exception:
                pass
        self._log(
            {
                "event": "worker_stopped",
                "worker": name,
                "stats": stats,
                "unfinished_threads": stuck,
                "failure": failure or None,
            }
        )
        sys.stdout.flush()
        if failure:
            raise SystemExit(EXIT_FATAL)
        if stuck:
            # Their leases expire and are reclaimed; nothing is marked complete without a fence.
            raise SystemExit(EXIT_STUCK)

    def _log(self, record):
        self.stdout.write(json.dumps(record))
        self.stdout.flush()

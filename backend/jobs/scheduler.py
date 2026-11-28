"""Periodic scheduling (master guide §6.5).

Each schedule inserts at most one job per slot: a unique (schedule_name, scheduled_slot)
constraint makes duplicate ticks, restarts and competing schedulers harmless. A tick only ever
enqueues the *current* slot, so a long outage catches up with at most one overdue job instead
of one per missed slot. One process at a time acts as leader via a PostgreSQL advisory lock
held on the scheduler thread's own connection.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.db import connection
from django.utils import timezone

from jobs.queue import enqueue

LEADER_LOCK_KEY = 7_352_701_606  # Arbitrary, stable advisory-lock key for the scheduler leader.


@dataclass(frozen=True)
class Schedule:
    kind: str
    period: timedelta
    priority: int = 0


SCHEDULES: dict[str, Schedule] = {
    "maintenance": Schedule(kind="maintenance.run", period=timedelta(hours=1), priority=5),
}
# CPSC refresh (T09, §2.1): every 6 hours, but only when CPSC_SCHEDULE_ENABLED is set. Off by default,
# so no environment fetches the live feed in the background unless an operator opts in.
CPSC_SCHEDULE_NAME = "cpsc-refresh"
CPSC_SCHEDULE = Schedule(kind="cpsc.refresh", period=timedelta(hours=6), priority=3)


def active_schedules() -> dict[str, Schedule]:
    schedules = dict(SCHEDULES)
    if getattr(settings, "CPSC_SCHEDULE_ENABLED", False):
        schedules[CPSC_SCHEDULE_NAME] = CPSC_SCHEDULE
    return schedules


def slot_for(now: datetime, period: timedelta) -> datetime:
    seconds = int(period.total_seconds())
    epoch = int(now.timestamp())
    return datetime.fromtimestamp(epoch - epoch % seconds, tz=UTC)


def tick(now: datetime | None = None, schedules: dict[str, Schedule] | None = None) -> list[dict]:
    now = now or timezone.now()
    created = []
    for name, schedule in (schedules or active_schedules()).items():
        slot = slot_for(now, schedule.period)
        job, new = enqueue(
            schedule.kind,
            {"slot": slot.isoformat()},
            schedule_name=name,
            scheduled_slot=slot,
            priority=schedule.priority,
        )
        created.append({"schedule": name, "slot": slot.isoformat(), "job_id": str(job.id), "created": new})
    return created


def try_become_leader() -> bool:
    """Take the session-level advisory lock on this thread's connection. Non-blocking."""
    with connection.cursor() as cursor:
        cursor.execute("select pg_try_advisory_lock(%s)", [LEADER_LOCK_KEY])
        return bool(cursor.fetchone()[0])


def release_leadership() -> None:
    try:
        with connection.cursor() as cursor:
            cursor.execute("select pg_advisory_unlock(%s)", [LEADER_LOCK_KEY])
    finally:
        connection.close()  # Closing the session also releases the lock if the unlock failed.

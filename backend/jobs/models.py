"""Durable PostgreSQL job queue (master guide §6.2 Job, §6.5; T06).

The persisted row is authoritative. A lease token fences every state change made by the worker
that holds it: completion, failure and extension all check the token and the lease expiry.
"""

import uuid

from django.db import models
from django.utils import timezone

from accounts.models import Tenant, User


class Job(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        LEASED = "leased", "Leased by a worker"
        SUCCEEDED = "succeeded", "Succeeded"
        DEAD = "dead", "Dead (needs an operator)"
        CANCELLED = "cancelled", "Cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=60)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED)
    priority = models.SmallIntegerField(default=0)
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=3)
    available_at = models.DateTimeField(default=timezone.now)
    lease_token = models.UUIDField(null=True, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    leased_by = models.CharField(max_length=100, blank=True)
    dedupe_key = models.CharField(max_length=200, null=True, blank=True)
    schedule_name = models.CharField(max_length=60, null=True, blank=True)
    scheduled_slot = models.DateTimeField(null=True, blank=True)
    result = models.JSONField(null=True, blank=True)
    last_error_code = models.CharField(max_length=60, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["dedupe_key"],
                condition=models.Q(dedupe_key__isnull=False),
                name="jobs_job_dedupe_unique",
            ),
            models.UniqueConstraint(
                fields=["schedule_name", "scheduled_slot"],
                condition=models.Q(schedule_name__isnull=False),
                name="jobs_job_schedule_slot_unique",
            ),
            models.CheckConstraint(
                condition=~models.Q(status="leased")
                | models.Q(lease_token__isnull=False, lease_expires_at__isnull=False),
                name="jobs_job_leased_has_token",
            ),
        ]
        indexes = [
            models.Index(
                fields=["-priority", "available_at"],
                condition=models.Q(status="queued"),
                name="jobs_job_queued_idx",
            ),
            models.Index(
                fields=["lease_expires_at"], condition=models.Q(status="leased"), name="jobs_job_leased_idx"
            ),
        ]

    def __str__(self):
        return f"{self.kind} {self.id} ({self.status})"


class JobEvent(models.Model):
    """Append-only run history: every lease, outcome, reclaim and operator action."""

    class Kind(models.TextChoices):
        ENQUEUED = "enqueued", "Enqueued"
        LEASED = "leased", "Leased"
        SUCCEEDED = "succeeded", "Succeeded"
        RETRY_SCHEDULED = "retry_scheduled", "Failed; retry scheduled"
        DEAD = "dead", "Dead"
        LEASE_EXPIRED = "lease_expired", "Lease expired; reclaimed"
        STALE_REJECTED = "stale_rejected", "Stale lease holder rejected"
        OPERATOR_RETRY = "operator_retry", "Operator retry"
        RELEASED = "released", "Released at shutdown"

    id = models.BigAutoField(primary_key=True)
    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    attempt = models.PositiveIntegerField()
    worker = models.CharField(max_length=100, blank=True)
    actor = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    detail = models.JSONField(default=dict)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        indexes = [models.Index(fields=["job", "id"], name="jobs_event_job_idx")]

    def __str__(self):
        return f"{self.kind} {self.job_id} #{self.attempt}"

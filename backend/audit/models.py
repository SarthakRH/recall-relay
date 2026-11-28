import uuid

from django.db import models
from django.db.models.expressions import RawSQL
from django.utils import timezone

from accounts.models import Tenant, User
from common.models import ImmutableModel


class AuditEvent(ImmutableModel):
    """Append-only record of a consequential change (master guide §6.2).

    The application refuses updates and deletes, and a database trigger enforces the same
    (migration 0002). Metadata holds identifiers and short labels, never free-form evidence text.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Database-assigned, increasing in insert order. Timestamps can tie; this cannot.
    sequence = models.BigIntegerField(
        unique=True, editable=False, db_default=RawSQL("nextval('audit_event_sequence')", [])
    )
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    actor = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    system_job = models.ForeignKey(
        "jobs.Job", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    action = models.CharField(max_length=60)
    object_type = models.CharField(max_length=40)
    object_id = models.UUIDField()
    case = models.ForeignKey("cases.Case", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    case_version = models.PositiveIntegerField(null=True, blank=True)
    metadata = models.JSONField(default=dict)
    request_id = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(actor__isnull=False, system_job__isnull=True)
                | models.Q(actor__isnull=True, system_job__isnull=False),
                name="audit_event_user_or_system_job",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "created_at"], name="audit_event_tenant_time_idx"),
            models.Index(fields=["case", "created_at"], name="audit_event_case_time_idx"),
        ]

    def __str__(self):
        return f"{self.action} {self.object_type} {self.object_id}"

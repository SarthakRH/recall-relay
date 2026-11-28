import uuid

from django.db import models
from django.utils import timezone

from accounts.models import Tenant, User


class Notification(models.Model):
    """A durable, tenant-scoped in-app notification event (T14).

    Safe event metadata only: recipient, originating actor, action type, case/task links,
    timestamps, and read state. Never contains evidence text, questions, or secrets.
    """

    class Action(models.TextChoices):
        TASK_ASSIGNED = "task_assigned", "Evidence request assigned"
        TASK_ANSWERED = "task_answered", "Evidence request answered"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="+")
    recipient = models.ForeignKey(User, on_delete=models.CASCADE, related_name="notifications")
    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    action = models.CharField(max_length=50, choices=Action.choices)
    case = models.ForeignKey("cases.Case", on_delete=models.CASCADE, related_name="+")
    task = models.ForeignKey(
        "cases.EvidenceTask", on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    dedupe_key = models.CharField(max_length=255, unique=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(
                fields=["tenant", "recipient", "read_at", "-created_at"],
                name="notif_tenant_recip_read_idx",
            ),
            models.Index(
                fields=["tenant", "recipient", "-created_at"],
                name="notif_tenant_recip_time_idx",
            ),
        ]

    def __str__(self):
        return f"Notification {self.id} for {self.recipient} ({self.action})"

    @property
    def is_read(self) -> bool:
        return self.read_at is not None

    def mark_read(self, timestamp=None):
        if self.read_at is None:
            self.read_at = timestamp or timezone.now()
            self.save(update_fields=["read_at"])


class EmailOutbox(models.Model):
    """One delivery intent per account token, with no persisted message or raw token."""

    class State(models.TextChoices):
        PENDING = "pending", "Pending"
        UNCERTAIN = "uncertain", "Send outcome unknown"
        ACCEPTED = "accepted", "Accepted by local adapter"
        SKIPPED = "skipped", "Token no longer deliverable"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    invitation = models.OneToOneField(
        "accounts.Invitation", on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    password_reset = models.OneToOneField(
        "accounts.PasswordResetToken", on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    state = models.CharField(max_length=16, choices=State.choices, default=State.PENDING)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(invitation__isnull=False, password_reset__isnull=True)
                    | models.Q(invitation__isnull=True, password_reset__isnull=False)
                ),
                name="email_outbox_one_account_token",
            )
        ]

    def __str__(self):
        return f"Account email {self.pk} ({self.state})"

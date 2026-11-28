import uuid

from django.db import models
from django.utils import timezone


class IdempotencyRecord(models.Model):
    """The recorded outcome of one keyed request (master guide §6.2). Retain 30 days (cleanup: T17)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey("accounts.Tenant", on_delete=models.PROTECT, related_name="+")
    actor = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="+")
    route = models.CharField(max_length=100)
    key = models.CharField(max_length=128)
    request_hash = models.CharField(max_length=64)
    response_status = models.PositiveSmallIntegerField()
    response_body = models.JSONField()
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "actor", "route", "key"], name="common_idempotency_scope_unique"
            ),
        ]

    def __str__(self):
        return f"{self.route} {self.key}"


class ImmutableRowError(Exception):
    pass


class ImmutableModel(models.Model):
    """Rows are written once. Corrections create new rows (master guide §6.2)."""

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ImmutableRowError(f"{type(self).__name__} rows are immutable")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ImmutableRowError(f"{type(self).__name__} rows are immutable")

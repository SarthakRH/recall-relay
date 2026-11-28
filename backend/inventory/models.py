import uuid

from django.db import models
from django.utils import timezone

from accounts.models import Tenant, User
from common.models import ImmutableModel


class InventoryImport(models.Model):
    """A staged CSV upload. Rows are previewed before any stock changes (master guide §7.6)."""

    class Status(models.TextChoices):
        PREVIEWED = "previewed", "Previewed"
        REJECTED = "rejected", "Rejected (file-level errors)"
        COMMITTED = "committed", "Committed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    submitted_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    idempotency_key = models.CharField(max_length=128, null=True, blank=True)
    file_name = models.CharField(max_length=255)
    file_size = models.PositiveIntegerField()
    file_sha256 = models.CharField(max_length=64)
    # Held in the database until restricted object storage exists (T08).
    source_bytes = models.BinaryField()
    mapping = models.JSONField()
    mapping_sha256 = models.CharField(max_length=64)
    status = models.CharField(max_length=20, choices=Status.choices)
    file_errors = models.JSONField(default=list)
    rows = models.JSONField(default=list)
    row_count = models.PositiveIntegerField(default=0)
    valid_row_count = models.PositiveIntegerField(default=0)
    error_row_count = models.PositiveIntegerField(default=0)
    excluded_rows = models.JSONField(default=list)
    commit_summary = models.JSONField(null=True, blank=True)
    committed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    committed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "idempotency_key"],
                condition=models.Q(idempotency_key__isnull=False),
                name="inventory_import_tenant_idempotency_unique",
            ),
        ]
        indexes = [models.Index(fields=["tenant", "created_at"], name="inventory_import_tenant_idx")]

    def __str__(self):
        return f"{self.file_name} ({self.status})"


class InventoryItem(models.Model):
    """A stock line identified by the tenant's own external ID. Its facts live in revisions."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    external_id = models.CharField(max_length=128)
    current_revision = models.ForeignKey(
        "InventoryRevision", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    archived_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "external_id"], name="inventory_item_tenant_external_unique"
            ),
        ]

    def __str__(self):
        return self.external_id


class InventoryRevision(ImmutableModel):
    """Immutable snapshot of one item's imported facts. Raw strings are kept exactly as supplied."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name="revisions")
    revision = models.PositiveIntegerField()
    content_hash = models.CharField(max_length=64)
    product_name = models.CharField(max_length=500)
    quantity = models.PositiveIntegerField()
    location = models.CharField(max_length=255)
    brand_raw = models.CharField(max_length=128, null=True, blank=True)
    brand_norm = models.CharField(max_length=128, null=True, blank=True)
    model_raw = models.CharField(max_length=128, null=True, blank=True)
    model_norm = models.CharField(max_length=128, null=True, blank=True)
    alternate_model_raw = models.CharField(max_length=128, null=True, blank=True)
    alternate_model_norm = models.CharField(max_length=128, null=True, blank=True)
    serial_raw = models.CharField(max_length=128, null=True, blank=True)
    date_code_raw = models.CharField(max_length=64, null=True, blank=True)
    lot_code_raw = models.CharField(max_length=64, null=True, blank=True)
    upc_raw = models.CharField(max_length=32, null=True, blank=True)
    upc_norm = models.CharField(max_length=32, null=True, blank=True)
    sku_raw = models.CharField(max_length=128, null=True, blank=True)
    # Date-only or unknown-timezone values stay as the supplied text (§6.1).
    observed_at_raw = models.CharField(max_length=64, null=True, blank=True)
    raw_row = models.JSONField()
    source_import = models.ForeignKey(InventoryImport, on_delete=models.PROTECT, related_name="+")
    source_row_number = models.PositiveIntegerField()
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["item", "revision"], name="inventory_revision_item_revision_unique"
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "model_norm"], name="inventory_rev_model_idx"),
            models.Index(fields=["tenant", "brand_norm"], name="inventory_rev_brand_idx"),
            models.Index(fields=["tenant", "upc_norm"], name="inventory_rev_upc_idx"),
        ]

    def __str__(self):
        return f"{self.item_id} r{self.revision}"

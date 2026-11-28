import uuid

from django.db import models
from django.utils import timezone

from accounts.models import Tenant, User
from common.models import ImmutableModel
from inventory.models import InventoryItem, InventoryRevision
from recalls.models import Recall, RecallPublication, RecallRevision


class Candidate(ImmutableModel):
    """Why one inventory revision was retrieved for one notice revision under one rule version."""

    class Kind(models.TextChoices):
        EXACT = "exact", "Exact listed model"
        AMBIGUOUS = "ambiguous", "Ambiguous"
        CONFLICTING = "conflicting", "Conflicting identifiers"
        MISSING_IDENTIFIERS = "missing_identifiers", "Missing identifiers"
        UNLISTED_MODEL = "unlisted_model", "Brand named, model not listed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    inventory_revision = models.ForeignKey(InventoryRevision, on_delete=models.PROTECT, related_name="+")
    recall_revision = models.ForeignKey(RecallRevision, on_delete=models.PROTECT, related_name="+")
    rule_version = models.CharField(max_length=40)
    kind = models.CharField(max_length=30, choices=Kind.choices)
    reasons = models.JSONField()
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    system_job = models.ForeignKey(
        "jobs.Job", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(created_by__isnull=False, system_job__isnull=True)
                | models.Q(created_by__isnull=True, system_job__isnull=False),
                name="cases_candidate_user_or_system_job",
            ),
            models.UniqueConstraint(
                fields=["tenant", "inventory_revision", "recall_revision", "rule_version"],
                name="cases_candidate_unique_per_rule",
            ),
        ]

    def __str__(self):
        return f"{self.kind} candidate {self.id}"


class Case(models.Model):
    """The single durable investigation for one inventory item and one recall (master guide §6.2)."""

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        NEEDS_EVIDENCE = "needs_evidence", "Needs evidence"
        REVIEW_READY = "review_ready", "Review ready"
        ACTION_PENDING_ACK = "action_pending_ack", "Action pending acknowledgement"
        RESOLVED = "resolved", "Resolved"
        REOPENED = "reopened", "Reopened"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    inventory_item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name="cases")
    recall = models.ForeignKey(Recall, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.OPEN)
    version = models.PositiveIntegerField(default=1)
    assigned_reviewer = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    opened_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    opened_reason = models.TextField()
    last_candidate = models.ForeignKey(Candidate, on_delete=models.PROTECT, related_name="+")
    last_screened_inventory_revision = models.ForeignKey(
        InventoryRevision, on_delete=models.PROTECT, related_name="+"
    )
    last_screened_recall_revision = models.ForeignKey(
        RecallRevision, on_delete=models.PROTECT, related_name="+"
    )
    # Publication order, not revision numbers, decides whether a re-screen is newer (null: legacy row).
    last_screened_publication = models.ForeignKey(
        RecallPublication, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    resolution = models.CharField(max_length=30, blank=True)
    resolution_reason = models.TextField(blank=True)
    resolved_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "inventory_item", "recall"], name="cases_case_unique_item_recall"
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "status", "updated_at"], name="cases_case_tenant_status_idx")
        ]

    def __str__(self):
        return f"Case {self.id} ({self.status})"


class CaseResolution(models.TextChoices):
    ACTION_COMPLETED = "action_completed", "Internal hold recorded and physical action acknowledged"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence", "Insufficient evidence to act (not a clearance)"
    DUPLICATE = "duplicate", "Duplicate of another case"
    NOT_APPLICABLE = "not_applicable", "Reviewer documented that the notice does not apply"


class Evidence(ImmutableModel):
    """Text evidence with provenance. Content is immutable; corrections are new rows (master guide §6.2)."""

    class Origin(models.TextChoices):
        STOCK_CHECK = "stock_check", "Checked the physical stock"
        SUPPLIER_TRANSCRIPT = "supplier_transcript", "Transcribed from supplier correspondence"
        DOCUMENT = "document", "Copied from a document"
        OTHER = "other", "Other (explained in the note)"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    case = models.ForeignKey(Case, on_delete=models.PROTECT, related_name="evidence")
    kind = models.CharField(max_length=10, default="text")
    text = models.TextField()
    content_sha256 = models.CharField(max_length=64)
    origin = models.CharField(max_length=30, choices=Origin.choices)
    origin_note = models.CharField(max_length=500, blank=True)
    captured_at = models.DateTimeField()
    task = models.ForeignKey(
        "EvidenceTask", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    source_actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    verification_status = models.CharField(max_length=20, default="unverified")
    # kind "photo" only (T08): the ready photo and a snapshot of its hashes and transformation.
    # `text` is then the operator's caption; the image never decides whether a product is safe.
    photo = models.OneToOneField(
        "PhotoEvidence", on_delete=models.PROTECT, null=True, blank=True, related_name="accepted_evidence"
    )
    photo_provenance = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        indexes = [models.Index(fields=["tenant", "case"], name="cases_evidence_tenant_case_idx")]
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(kind="text") & models.Q(photo__isnull=True))
                | (models.Q(kind="photo") & models.Q(photo__isnull=False)),
                name="cases_evidence_kind_matches_photo",
            ),
        ]

    def __str__(self):
        return f"Evidence {self.id}"


class PhotoEvidence(models.Model):
    """Private photo candidate; it is not accepted text evidence while processing."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending verification"
        READY = "ready", "Verified for private download"
        FAILED = "failed", "Processing failed"

    class MediaType(models.TextChoices):
        JPEG = "image/jpeg", "JPEG"
        PNG = "image/png", "PNG"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    case = models.ForeignKey(Case, on_delete=models.PROTECT, related_name="photos")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    original_sha256 = models.CharField(max_length=64)
    # Raw bytes stay in quarantine; these object fields name only a sanitized derivative.
    quarantine_key = models.CharField(max_length=40, blank=True)
    quarantine_size = models.PositiveIntegerField(default=0)
    quarantine_sha256 = models.CharField(max_length=64, blank=True)
    quarantine_version_id = models.CharField(max_length=255, blank=True)
    object_key = models.CharField(max_length=40, blank=True)
    object_size = models.PositiveIntegerField(default=0)
    object_sha256 = models.CharField(max_length=64, blank=True)
    object_version_id = models.CharField(max_length=255, blank=True)
    media_type = models.CharField(max_length=10, choices=MediaType.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    failure_code = models.CharField(max_length=40, blank=True)
    # Set with `ready` by the processing job: how the derivative was produced from the original.
    transformation = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    ready_at = models.DateTimeField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)
    # Set only by `photo_cleanup --execute` after its retention and backup checks; the key is kept.
    quarantine_deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["tenant", "case", "status"], name="cases_photo_scope_status_idx")]
        constraints = [
            # A ready photo always names a derivative; raw quarantine bytes can never be "ready".
            models.CheckConstraint(
                condition=~models.Q(status="ready")
                | (
                    ~models.Q(object_key="")
                    & ~models.Q(object_sha256="")
                    & models.Q(object_size__gt=0)
                    & models.Q(ready_at__isnull=False)
                ),
                name="cases_photo_ready_has_derivative",
            ),
        ]

    def __str__(self):
        return f"Photo {self.id} ({self.status})"


class PhotoDerivativeObject(models.Model):
    """Every derivative a processing attempt wrote, recorded before it can be published (T08).

    Written in its own transaction right after the private write, so an attempt whose fenced
    completion then fails, or whose lease is lost, still leaves a record. Later cleanup may delete
    a recorded object only when its photo is terminal and the key is not the photo's `object_key`.
    """

    id = models.BigAutoField(primary_key=True)
    photo = models.ForeignKey(PhotoEvidence, on_delete=models.PROTECT, related_name="+")
    job_id = models.UUIDField()
    attempt = models.PositiveIntegerField()
    object_key = models.CharField(max_length=40)
    object_size = models.PositiveIntegerField()
    object_sha256 = models.CharField(max_length=64)
    object_version_id = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    deleted_at = models.DateTimeField(null=True, blank=True)  # Unpublished orphan removed by cleanup.

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["object_key"], name="cases_photo_derivative_key_unique"),
        ]

    def __str__(self):
        return f"Derivative {self.object_key} for photo {self.photo_id}"


class EvidenceTask(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        ANSWERED = "answered", "Answered"

    class Field(models.TextChoices):
        BRAND = "brand", "Brand"
        MODEL = "model", "Model number"
        SERIAL = "serial", "Serial number"
        DATE_CODE = "date_code", "Date code"
        UPC = "upc", "UPC"
        LABEL_TEXT = "label_text", "Full label text"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    case = models.ForeignKey(Case, on_delete=models.PROTECT, related_name="tasks")
    question = models.TextField()
    requested_fields = models.JSONField()
    assignee = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    due_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    answer = models.ForeignKey(Evidence, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    answered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["tenant", "assignee", "status"], name="cases_task_assignee_idx")]

    def __str__(self):
        return f"Task {self.id} ({self.status})"


class Proposal(models.Model):
    """A reviewable, digest-bound request for one internal action. The payload never changes."""

    class Type(models.TextChoices):
        INTERNAL_HOLD = "internal_hold", "Internal application hold"

    class Status(models.TextChoices):
        PENDING_REVIEW = "pending_review", "Pending review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        EXPIRED = "expired", "Expired"
        INVALIDATED = "invalidated", "Invalidated"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    case = models.ForeignKey(Case, on_delete=models.PROTECT, related_name="proposals")
    type = models.CharField(max_length=30, choices=Type.choices)
    payload = models.JSONField()
    digest = models.CharField(max_length=64)
    case_version = models.PositiveIntegerField()
    inventory_revision = models.ForeignKey(InventoryRevision, on_delete=models.PROTECT, related_name="+")
    recall_revision = models.ForeignKey(RecallRevision, on_delete=models.PROTECT, related_name="+")
    evidence_hashes = models.JSONField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING_REVIEW)
    status_reason = models.CharField(max_length=500, blank=True)
    expires_at = models.DateTimeField()
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["tenant", "case", "status"], name="cases_proposal_case_idx")]

    def __str__(self):
        return f"Proposal {self.id} ({self.status})"


class Approval(ImmutableModel):
    """The single final human decision on a proposal, bound to the exact digest reviewed."""

    class Decision(models.TextChoices):
        APPROVE = "approve", "Approved"
        REJECT = "reject", "Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    proposal = models.OneToOneField(Proposal, on_delete=models.PROTECT, related_name="approval")
    reviewer = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    decision = models.CharField(max_length=10, choices=Decision.choices)
    reason = models.TextField()
    proposal_digest = models.CharField(max_length=64)
    case_version = models.PositiveIntegerField()
    self_review = models.BooleanField(default=False)
    authenticated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    def __str__(self):
        return f"{self.decision} {self.proposal_id}"


class Hold(models.Model):
    """An application record that stock should be held. It is not proof of physical isolation."""

    class Status(models.TextChoices):
        RECORDED = "recorded", "Application hold recorded; physical action not confirmed"
        ACKNOWLEDGED = "acknowledged", "Physical action acknowledged"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    case = models.ForeignKey(Case, on_delete=models.PROTECT, related_name="holds")
    proposal = models.OneToOneField(Proposal, on_delete=models.PROTECT, related_name="hold")
    inventory_revision = models.ForeignKey(InventoryRevision, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField()
    location = models.CharField(max_length=255)
    assigned_to = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.RECORDED)
    approved_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    approved_at = models.DateTimeField()
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            # One hold per case (§6.2 "unique active hold"); release is a later, reviewed operation.
            models.UniqueConstraint(fields=["case"], name="cases_hold_one_per_case"),
        ]

    def __str__(self):
        return f"Hold {self.id} ({self.status})"


class Acknowledgement(ImmutableModel):
    """What a person says physically happened, and when. Never inferred from a click elsewhere."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    hold = models.ForeignKey(Hold, on_delete=models.PROTECT, related_name="acknowledgements")
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    text = models.TextField()
    occurred_at = models.DateTimeField()
    evidence_ids = models.JSONField(default=list)
    submission_key = models.CharField(max_length=128)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["hold", "actor", "submission_key"], name="cases_ack_unique_submission"
            ),
        ]

    def __str__(self):
        return f"Acknowledgement {self.id}"


class RescreenFanout(models.Model):
    """Progress of one publication's global re-screen. Complete only after the final batch commits."""

    publication = models.OneToOneField(RecallPublication, on_delete=models.PROTECT, related_name="fanout")
    batches = models.PositiveIntegerField(default=0)
    items_visited = models.PositiveIntegerField(default=0)
    cases_changed = models.PositiveIntegerField(default=0)
    last_item_id = models.UUIDField(null=True, blank=True)
    started_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"fan-out {self.publication_id} ({'complete' if self.completed_at else 'in progress'})"


class WorkspaceRescreen(models.Model):
    """Per-workspace share of a publication's fan-out. `completed_at` is set only when the whole
    fan-out completes, because UUID batches interleave workspaces."""

    publication = models.ForeignKey(RecallPublication, on_delete=models.PROTECT, related_name="+")
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    items_visited = models.PositiveIntegerField(default=0)
    cases_changed = models.PositiveIntegerField(default=0)
    first_batch_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["publication", "tenant"], name="cases_workspace_rescreen_unique"),
        ]
        indexes = [models.Index(fields=["tenant", "completed_at"], name="cases_wsrescreen_tenant_idx")]

    def __str__(self):
        return f"{self.tenant_id} share of {self.publication_id}"

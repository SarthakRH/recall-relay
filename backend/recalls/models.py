"""Public recall notices. Global data with no tenant fields (master guide §6.1)."""

import uuid

from django.db import models
from django.utils import timezone

from common.models import ImmutableModel


class Recall(models.Model):
    class Source(models.TextChoices):
        CPSC = "cpsc", "CPSC"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.CharField(max_length=20, choices=Source.choices)
    # CPSC RecallID; the printed recall number is kept separately (§6.2).
    external_id = models.CharField(max_length=64)
    recall_number = models.CharField(max_length=64)
    current_revision = models.ForeignKey(
        "RecallRevision", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    # The publication is the identity of "what is current": every real transition of current content
    # (including A -> B -> A) is a new, higher generation. Content identity stays on the revision.
    current_publication = models.ForeignKey(
        "RecallPublication", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    # Latest retrieval time at which the current content was observed (bumped by identical repeats).
    # An older fetched response must not change the current content.
    current_observed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source", "external_id"], name="recalls_recall_source_external_unique"
            ),
        ]

    def __str__(self):
        return f"{self.get_source_display()} {self.recall_number}"


class RecallRevision(ImmutableModel):
    """One immutable version of a notice's public content.

    `content_hash` is computed under `hash_scheme`. Rows from the T03 fixture loader use
    `record-sha256` (the whole record, so a `LastPublishDate` bump differs); T09 feed rows use
    `cpsc-content-v1` (`cpsc_adapter.content_hash`). Old rows are never rewritten: feed ingestion
    recomputes the adapter hash from `original_record` when it compares against them.
    """

    class HashScheme(models.TextChoices):
        RECORD_SHA256 = "record-sha256", "Whole-record SHA-256 (T03 fixture loader)"
        CPSC_CONTENT_V1 = "cpsc-content-v1", "CPSC adapter content hash (T09 feed)"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recall = models.ForeignKey(Recall, on_delete=models.PROTECT, related_name="revisions")
    revision = models.PositiveIntegerField()
    content_hash = models.CharField(max_length=64)
    hash_scheme = models.CharField(
        max_length=20, choices=HashScheme.choices, default=HashScheme.RECORD_SHA256
    )
    # The stored feed response this revision was read from (null for fixture-loaded rows).
    feed_response = models.ForeignKey(
        "FeedResponse", on_delete=models.PROTECT, null=True, blank=True, related_name="revisions"
    )
    original_record = models.JSONField()
    payload_sha256 = models.CharField(max_length=64)
    payload_label = models.CharField(max_length=255)
    source_url = models.URLField(max_length=500)
    retrieved_at = models.DateTimeField()
    # The source gives dates without a timezone; keep them date-only (§6.1).
    recall_date = models.DateField(null=True, blank=True)
    last_publish_date = models.DateField(null=True, blank=True)
    title = models.TextField()
    description = models.TextField()
    notice_url = models.URLField(max_length=500, blank=True)
    extractor_version = models.CharField(max_length=40)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["recall", "content_hash"], name="recalls_revision_recall_hash_unique"
            ),
            models.UniqueConstraint(
                fields=["recall", "revision"], name="recalls_revision_recall_revision_unique"
            ),
        ]

    def __str__(self):
        return f"{self.recall} r{self.revision}"


class RecallIdentifier(ImmutableModel):
    """An identifier stated in the notice, with the exact text and position it came from."""

    class Kind(models.TextChoices):
        MODEL = "model", "Model"
        UPC = "upc", "UPC"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    revision = models.ForeignKey(RecallRevision, on_delete=models.PROTECT, related_name="identifiers")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    value_raw = models.CharField(max_length=128)
    value_norm = models.CharField(max_length=128)
    source_field = models.CharField(max_length=100)
    span_start = models.PositiveIntegerField()
    span_end = models.PositiveIntegerField()
    quote = models.TextField()
    qualifier = models.CharField(max_length=500, blank=True)
    range_wording = models.BooleanField(default=False)
    extractor_version = models.CharField(max_length=40)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["revision", "kind", "source_field", "span_start"],
                name="recalls_identifier_span_unique",
            ),
        ]
        indexes = [models.Index(fields=["kind", "value_norm"], name="recalls_identifier_value_idx")]

    def __str__(self):
        return f"{self.kind} {self.value_raw}"


class FeedState(models.Model):
    """Per-source ingestion state. Updated only inside a fenced job completion (T09).

    `watermark` is the last day whose recent one-day windows were all fetched by an incremental or
    bootstrap run. Reconciliation runs record coverage but never move it. It never moves backwards.
    """

    source = models.CharField(max_length=20, choices=Recall.Source.choices, unique=True)
    watermark = models.DateField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_success_run = models.ForeignKey(
        "FeedRun", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    version = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.source} watermark {self.watermark}"


class FeedRun(models.Model):
    """One finished attempt at a window plan: succeeded (all windows) or failed (nothing advanced).

    Written once per attempt; a succeeded run's `counts` are filled in the same transaction.
    """

    class Kind(models.TextChoices):
        INCREMENTAL = "incremental", "Incremental (watermark minus 48 hours to today)"
        BOOTSTRAP = "bootstrap", "Bootstrap (explicit range; sets the first watermark)"
        RECONCILIATION = "reconciliation", "Reconciliation (explicit historical range)"

    class Status(models.TextChoices):
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.CharField(max_length=20, choices=Recall.Source.choices)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    status = models.CharField(max_length=12, choices=Status.choices)
    plan_id = models.CharField(max_length=32)
    plan_version = models.CharField(max_length=20)
    first_day = models.DateField()
    last_day = models.DateField()
    previous_watermark = models.DateField(null=True, blank=True)
    watermark_after = models.DateField(null=True, blank=True)  # Stored watermark once this run committed.
    job = models.ForeignKey("jobs.Job", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    attempt = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(default=timezone.now)
    counts = models.JSONField(default=dict)
    error_code = models.CharField(max_length=60, blank=True)
    error_message = models.TextField(blank=True)
    failed_window = models.DateField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["source", "-finished_at"], name="recalls_feedrun_recent_idx"),
            models.Index(fields=["plan_id"], name="recalls_feedrun_plan_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(first_day__lte=models.F("last_day")), name="recalls_feedrun_window_order"
            ),
            models.CheckConstraint(
                condition=models.Q(status="succeeded", error_code="")
                | models.Q(status="failed", watermark_after__isnull=True),
                name="recalls_feedrun_outcome_consistent",
            ),
        ]

    def __str__(self):
        return f"{self.kind} {self.first_day}..{self.last_day} ({self.status})"


class FeedResponse(ImmutableModel):
    """The exact bytes of one HTTP response, in private storage, with provenance.

    Kept for failed runs too (for example an HTTP-200 HTML page), marked `accepted=False`.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(FeedRun, on_delete=models.PROTECT, related_name="responses")
    window_start = models.DateField()
    window_end = models.DateField()
    request_url = models.URLField(max_length=500)
    http_status = models.PositiveSmallIntegerField()
    content_type = models.CharField(max_length=200, blank=True)
    retrieved_at = models.DateTimeField()
    byte_length = models.PositiveIntegerField()
    payload_sha256 = models.CharField(max_length=64)
    storage_key = models.CharField(max_length=100)
    storage_version_id = models.CharField(max_length=255, blank=True)
    adapter_version = models.CharField(max_length=40)
    accepted = models.BooleanField()
    record_count = models.PositiveIntegerField(null=True, blank=True)  # Null when the body was rejected.
    error_code = models.CharField(max_length=60, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["run", "window_start"], name="recalls_feedresponse_run_window"),
        ]

    def __str__(self):
        return f"{self.window_start} {self.payload_sha256[:12]}"


class RecallPublication(ImmutableModel):
    """One transition of a recall's current content. Generations increase by one per recall.

    Identical repeat ingestion never creates a publication; reverting to earlier content does
    (with the earlier immutable revision). T10 re-screen jobs are keyed by publication.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recall = models.ForeignKey(Recall, on_delete=models.PROTECT, related_name="publications")
    generation = models.PositiveIntegerField()
    revision = models.ForeignKey(RecallRevision, on_delete=models.PROTECT, related_name="publications")
    previous_publication = models.OneToOneField(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="next_publication"
    )
    previous_revision = models.ForeignKey(
        RecallRevision, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    observed_at = models.DateTimeField()  # Retrieval time of the response that established it.
    feed_response = models.ForeignKey(
        FeedResponse, on_delete=models.PROTECT, null=True, blank=True, related_name="publications"
    )
    # The root re-screen job (null for backfilled or fixture-loaded publications, which have none).
    rescreen_job = models.OneToOneField(
        "jobs.Job", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["recall", "generation"], name="recalls_publication_generation"),
            models.CheckConstraint(
                condition=models.Q(generation__gte=1), name="recalls_publication_gen_positive"
            ),
            models.CheckConstraint(
                condition=~models.Q(previous_revision=models.F("revision"))
                | models.Q(previous_revision__isnull=True),
                name="recalls_publication_changes_content",
            ),
        ]

    def __str__(self):
        return f"{self.recall} g{self.generation} (r{self.revision.revision})"

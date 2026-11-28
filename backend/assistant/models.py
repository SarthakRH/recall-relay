"""Assistant runs and the shared, durable spending/request controls."""

import uuid
from decimal import Decimal

from django.db import models
from django.utils import timezone

from accounts.models import Tenant, User

MONEY = {"max_digits": 12, "decimal_places": 6}


class SpendLedger(models.Model):
    """UTC period cap. Overbilling is recorded truthfully and trips the circuit."""

    name = models.CharField(max_length=160, unique=True)
    rank = models.PositiveSmallIntegerField(default=0)
    blocked = models.BooleanField(default=False)
    limit_usd = models.DecimalField(**MONEY)
    spent_usd = models.DecimalField(default=Decimal("0"), **MONEY)
    reserved_usd = models.DecimalField(default=Decimal("0"), **MONEY)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(spent_usd__gte=0, reserved_usd__gte=0),
                name="assistant_ledger_non_negative",
            ),
        ]

    def __str__(self):
        return f"{self.name}: {self.spent_usd} spent, {self.reserved_usd} reserved of {self.limit_usd}"


class AssistantRun(models.Model):
    """One question about one case, and what it cost."""

    class Status(models.TextChoices):
        RESERVED = "reserved", "Reserved; request not yet settled"
        ANSWERED = "answered", "Answer validated against stored evidence"
        ABSTAINED = "abstained", "Answer failed validation; abstained"
        FAILED = "failed", "Request failed; nothing charged"
        COST_UNKNOWN = "cost_unknown", "Outcome unknown; reservation kept until reconciled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    case = models.ForeignKey("cases.Case", on_delete=models.PROTECT, related_name="+")
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    question = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.RESERVED)
    model = models.CharField(max_length=100)
    case_version = models.PositiveIntegerField()
    context_sha256 = models.CharField(max_length=64)
    input_token_bound = models.PositiveIntegerField()
    reserved_usd = models.DecimalField(**MONEY)
    cost_usd = models.DecimalField(null=True, blank=True, **MONEY)
    prompt_tokens = models.PositiveIntegerField(null=True, blank=True)
    completion_tokens = models.PositiveIntegerField(null=True, blank=True)
    generation_id = models.CharField(max_length=200, blank=True)
    error_code = models.CharField(max_length=40, blank=True)
    validation_errors = models.JSONField(default=list)
    # Bounded, text-free failure record (codes, field names, source IDs, lengths); never the answer.
    diagnostics = models.JSONField(default=dict)
    answer = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    completed_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    deadline_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["tenant", "case", "created_at"], name="assistant_run_case_idx")]

    def __str__(self):
        return f"Assistant run {self.id} ({self.status})"


class AIRequest(models.Model):
    """One HTTP attempt; unknown spend remains attached to its original UTC buckets."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(AssistantRun, on_delete=models.PROTECT, related_name="requests")
    attempt = models.PositiveSmallIntegerField()
    purpose = models.CharField(max_length=16, default="initial")
    model = models.CharField(max_length=100)
    price_version = models.CharField(max_length=100)
    input_token_bound = models.PositiveIntegerField(default=8192)
    payload_sha256 = models.CharField(max_length=64, blank=True)
    state = models.CharField(max_length=16, default="reserved")
    ledgers = models.ManyToManyField(SpendLedger, related_name="requests")
    reserved_usd = models.DecimalField(**MONEY)
    cost_usd = models.DecimalField(null=True, blank=True, **MONEY)
    overrun_usd = models.DecimalField(default=Decimal("0"), **MONEY)
    generation_id = models.CharField(max_length=200, blank=True)
    receipt_id = models.CharField(max_length=200, blank=True)
    actual_model = models.CharField(max_length=100, blank=True)
    provider = models.CharField(max_length=100, blank=True)
    usage = models.JSONField(default=dict)
    latency_ms = models.PositiveIntegerField(null=True, blank=True)
    error_code = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    settled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["run", "attempt"], name="ai_request_run_attempt"),
            models.UniqueConstraint(
                fields=["receipt_id"], condition=~models.Q(receipt_id=""), name="ai_request_receipt"
            ),
            models.UniqueConstraint(
                fields=["generation_id"], condition=~models.Q(generation_id=""), name="ai_request_generation"
            ),
            models.CheckConstraint(
                condition=models.Q(reserved_usd__gte=0)
                & (models.Q(cost_usd__isnull=True) | models.Q(cost_usd__gte=0)),
                name="ai_request_non_negative",
            ),
        ]
        indexes = [models.Index(fields=["state"], name="ai_request_state_idx")]

    def __str__(self):
        return f"AI request {self.pk} ({self.state})"


class RouteControl(models.Model):
    model = models.CharField(max_length=100, unique=True)
    failures = models.PositiveSmallIntegerField(default=0)
    window_at = models.DateTimeField(default=timezone.now)
    open_until = models.DateTimeField(null=True, blank=True)
    probe_request = models.UUIDField(null=True, blank=True)
    disabled = models.BooleanField(default=False)

    def __str__(self):
        return f"Route {self.model}"


class AgentRun(models.Model):
    """T12 bounded Case Assistant orchestration (master guide §8). Accounting stays on `ledger_run`."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        WAITING_FOR_HUMAN = "waiting_for_human", "Result or handoff ready for a person"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"
        STALE = "stale", "Context changed; recompute"

    TERMINAL = ("waiting_for_human", "succeeded", "failed", "cancelled", "stale")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    case = models.ForeignKey("cases.Case", on_delete=models.PROTECT, related_name="+")
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    parent_run = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    question = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.QUEUED)
    outcome = models.CharField(max_length=20, blank=True)
    error_code = models.CharField(max_length=40, blank=True)
    job = models.OneToOneField("jobs.Job", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    ledger_run = models.OneToOneField(
        AssistantRun, on_delete=models.PROTECT, null=True, blank=True, related_name="agent_run"
    )
    model = models.CharField(max_length=100)
    prompt_version = models.CharField(max_length=20)
    # Snapshot taken when the run is created; any later difference makes the result stale.
    case_version = models.PositiveIntegerField()
    snapshot = models.JSONField(default=dict)
    snapshot_sha256 = models.CharField(max_length=64)
    stale = models.BooleanField(default=False)
    stale_reason = models.CharField(max_length=60, blank=True)
    tool_executions = models.PositiveSmallIntegerField(default=0)
    result = models.JSONField(null=True, blank=True)
    cancel_requested_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    started_at = models.DateTimeField(null=True, blank=True)
    deadline_at = models.DateTimeField(null=True, blank=True)  # started_at + 180 s; never reset on restart.
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["tenant", "case", "created_at"], name="agent_run_case_idx")]
        constraints = [
            # At most one active run per case: duplicate starts cannot multiply spending.
            models.UniqueConstraint(
                fields=["case"],
                condition=models.Q(status__in=["queued", "running"]),
                name="agent_run_one_active_per_case",
            ),
            models.CheckConstraint(condition=models.Q(tool_executions__lte=6), name="agent_run_tool_cap"),
        ]

    def __str__(self):
        return f"Agent run {self.id} ({self.status})"


class AgentStep(models.Model):
    """Append-only step history. Tool steps are unique by (run, tool_call_id) and by number."""

    run = models.ForeignKey(AgentRun, on_delete=models.PROTECT, related_name="steps")
    number = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=10)  # model | tool | final | system
    request = models.ForeignKey(AIRequest, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    tool_call_id = models.CharField(max_length=100, blank=True)
    tool_name = models.CharField(max_length=60, blank=True)
    arguments = models.JSONField(null=True, blank=True)
    status = models.CharField(max_length=10)  # ok | rejected | failed
    error_code = models.CharField(max_length=40, blank=True)
    # Validated, bounded tool result as shown to the model. Server-built; never raw model prose.
    result = models.JSONField(null=True, blank=True)
    summary = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["run", "number"], name="agent_step_run_number"),
            models.UniqueConstraint(
                fields=["run", "tool_call_id"],
                condition=~models.Q(tool_call_id=""),
                name="agent_step_run_tool_call",
            ),
        ]

    def __str__(self):
        return f"Step {self.number} of {self.run_id}"


class AssistantDraft(models.Model):
    """Reviewable draft only: not a proposal, task, hold or notification. A person acts on it manually."""

    class Kind(models.TextChoices):
        EVIDENCE_REQUEST = "evidence_request", "Draft evidence request"
        INTERNAL_HOLD = "internal_hold", "Draft internal application hold"
        REVIEWER_HANDOFF = "reviewer_handoff", "Handoff to a human reviewer"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(AgentRun, on_delete=models.PROTECT, related_name="drafts")
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+")
    case = models.ForeignKey("cases.Case", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    tool_call_id = models.CharField(max_length=100)
    payload = models.JSONField()
    action_ready = models.BooleanField(default=False)
    status = models.CharField(max_length=10, default="draft")  # draft | stale
    case_version = models.PositiveIntegerField()
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["run", "tool_call_id"], name="assistant_draft_run_call"),
        ]

    def __str__(self):
        return f"{self.kind} draft {self.id}"

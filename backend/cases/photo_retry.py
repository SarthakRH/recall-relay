"""Operator-authorized retry of a photo whose processing stopped (T08, on T06's operator retry).

Rechecks live operator membership and case scope, then under the photo row lock requires the
photo to be pending (never ready, attached or failed: a rejected image needs a new upload), its
quarantined original to be present, and its job to be dead or cancelled. T06 `operator_retry`
then grants exactly one more attempt under the job row lock, keeping the attempt history, so a
queued or running job, or a concurrent retry, cannot be duplicated. A missing job is re-enqueued
under the same dedupe key.
"""

from django.db import transaction
from rest_framework import status
from rest_framework.exceptions import APIException, PermissionDenied

from accounts.models import Role
from audit.services import record
from cases.models import PhotoEvidence
from cases.photo_evidence import _current_context
from cases.photo_processing import enqueue_photo_processing, processing_dedupe_key
from cases.selectors import get_case
from common.scoping import TenantContext, get_scoped_or_404
from jobs.models import Job
from jobs.queue import NotRetryable, operator_retry

MAX_REASON = 500


class PhotoRetryRefused(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "This photo cannot be retried."
    default_code = "photo_retry_refused"


def retry_photo_processing(ctx: TenantContext, case_id, photo_id, *, reason: str, request_id="") -> Job:
    current = _current_context(ctx)
    if not current.has_role(Role.OPERATOR):
        raise PermissionDenied("Operator role required.", code="role_required")
    reason = (reason or "").strip()[:MAX_REASON]
    if not reason:
        raise PhotoRetryRefused("A reason is required.", code="reason_required")
    case = get_case(current, case_id)
    with transaction.atomic():
        photo = get_scoped_or_404(
            PhotoEvidence.objects.select_for_update().filter(case=case), current, photo_id
        )
        if photo.status != PhotoEvidence.Status.PENDING:
            raise PhotoRetryRefused(
                f"The photo is {photo.status}; only stopped processing can be retried.",
                code="photo_not_pending",
            )
        if not photo.quarantine_key or photo.quarantine_deleted_at is not None:
            raise PhotoRetryRefused(
                "The uploaded original is no longer available.", code="original_unavailable"
            )
        job = Job.objects.select_for_update().filter(dedupe_key=processing_dedupe_key(photo.pk)).first()
        if job is None:
            job = enqueue_photo_processing(photo)
            previous = "missing"
        elif job.status in (Job.Status.QUEUED, Job.Status.LEASED):
            raise PhotoRetryRefused("Processing is already queued or running.", code="processing_active")
        elif job.status not in (Job.Status.DEAD, Job.Status.CANCELLED):
            raise PhotoRetryRefused(
                "Processing finished; this photo cannot be retried.", code="processing_finished"
            )
        else:
            previous = job.status
            try:
                job = operator_retry(job.pk, actor=current.user, reason=reason)
            except NotRetryable as exc:  # Defensive: the row lock above makes this unreachable.
                raise PhotoRetryRefused(str(exc), code="processing_active") from exc
        record(
            current,
            "photo.processing_retried",
            photo,
            case=case,
            metadata={"job_id": str(job.pk), "previous_job_status": previous, "reason": reason},
            request_id=request_id,
        )
    return job

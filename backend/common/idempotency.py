"""Idempotency-Key handling for consequential POSTs (master guide §6.4 rule 5, §7.1).

Same key and same body: the recorded response is replayed with `Idempotent-Replayed: true`.
Same key and a different body: 409 IDEMPOTENCY_CONFLICT. Keys are scoped by tenant, actor and route.
Only successful responses are recorded, so a failed attempt can be retried with the same key.
"""

import re

from django.db import IntegrityError, transaction
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.response import Response

from common.identifiers import canonical_sha256
from common.models import IdempotencyRecord
from common.scoping import TenantContext

KEY_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


class IdempotencyKeyRequired(APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "An Idempotency-Key header (8-128 letters, digits, '.', '_', ':' or '-') is required."
    default_code = "idempotency_key_required"


class IdempotencyConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "This Idempotency-Key was already used with a different request."
    default_code = "idempotency_conflict"


def run_idempotent(ctx: TenantContext, request, route: str, handler) -> Response:
    """`handler()` returns `(status_code, body)` and runs inside the same transaction as the record."""
    key = request.headers.get("Idempotency-Key", "")
    if not KEY_PATTERN.fullmatch(key):
        raise IdempotencyKeyRequired()
    request_hash = canonical_sha256(request.data if isinstance(request.data, dict) else {})
    scope = {"tenant_id": ctx.tenant.id, "actor": ctx.user, "route": route, "key": key}

    try:
        with transaction.atomic():
            existing = IdempotencyRecord.objects.select_for_update().filter(**scope).first()
            if existing is not None:
                return _replay(existing, request_hash)
            status_code, body = handler()
            IdempotencyRecord.objects.create(
                **scope, request_hash=request_hash, response_status=status_code, response_body=body
            )
    except IntegrityError:
        # A concurrent request with the same key won; its effects stand and ours rolled back.
        return _replay(IdempotencyRecord.objects.get(**scope), request_hash)
    return Response(body, status=status_code)


def _replay(record: IdempotencyRecord, request_hash: str) -> Response:
    if record.request_hash != request_hash:
        raise IdempotencyConflict()
    return Response(
        record.response_body, status=record.response_status, headers={"Idempotent-Replayed": "true"}
    )

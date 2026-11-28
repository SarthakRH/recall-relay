"""Opaque signed cursor pagination (master guide §7.1).

A cursor holds the tenant, endpoint scope and last `(created_at, id)`. It is signed, not
encrypted, and it is never an authorization token: the query stays tenant-scoped either way.
"""

import uuid
from datetime import datetime

from django.core import signing
from django.db.models import Q, QuerySet
from rest_framework.exceptions import ValidationError

from common.scoping import TenantContext

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100


def _invalid(message: str):
    return ValidationError({"cursor": [message]}, code="invalid_cursor")


def paginate(request, queryset: QuerySet, ctx: TenantContext, *, scope: str, serialize) -> dict:
    """Newest first by `(created_at, id)`. Returns `results`, `next_cursor` and `has_more`."""
    try:
        size = int(request.query_params.get("limit", DEFAULT_PAGE_SIZE))
    except ValueError:
        size = DEFAULT_PAGE_SIZE
    size = max(1, min(size, MAX_PAGE_SIZE))
    salt = f"recall-relay.cursor.{scope}"

    raw_cursor = request.query_params.get("cursor")
    if raw_cursor:
        try:
            data = signing.loads(raw_cursor, salt=salt)
            if data["t"] != str(ctx.tenant.id):
                raise _invalid("This cursor belongs to a different workspace.")
            created_at, last_id = datetime.fromisoformat(data["c"]), uuid.UUID(data["i"])
        except (signing.BadSignature, KeyError, TypeError, ValueError) as exc:
            raise _invalid("This cursor is invalid. Reload the list.") from exc
        queryset = queryset.filter(Q(created_at__lt=created_at) | Q(created_at=created_at, id__lt=last_id))

    rows = list(queryset.order_by("-created_at", "-id")[: size + 1])
    has_more = len(rows) > size
    rows = rows[:size]
    next_cursor = None
    if has_more:
        last = rows[-1]
        next_cursor = signing.dumps(
            {"t": str(ctx.tenant.id), "c": last.created_at.isoformat(), "i": str(last.id)}, salt=salt
        )
    return {"results": [serialize(row) for row in rows], "next_cursor": next_cursor, "has_more": has_more}

"""Inventory import services. Role and tenant scope are checked here (master guide §5.1, §7.6)."""

import hashlib

from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException

from accounts.models import Role, Tenant
from common.identifiers import canonical_sha256, normalize_identifier
from common.scoping import TenantContext, get_scoped_or_404, require_role
from inventory.csv_import import parse_inventory_csv
from inventory.models import InventoryImport, InventoryItem, InventoryRevision


class ImportConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The import cannot be committed in its current state."
    default_code = "import_conflict"


class ImportHasRowErrors(APIException):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_detail = "Some rows are invalid. Fix the file, or explicitly exclude the listed rows."
    default_code = "import_has_row_errors"


class IdempotencyConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "This idempotency key was already used with different content."
    default_code = "idempotency_conflict"


def create_import(ctx: TenantContext, *, file_name: str, data: bytes, mapping: dict, idempotency_key=None):
    """Parse and stage a CSV for preview. No stock changes happen here."""
    require_role(ctx, Role.OPERATOR)
    parsed = parse_inventory_csv(data, mapping)

    if idempotency_key:
        existing = InventoryImport.objects.filter(
            tenant_id=ctx.tenant.id, idempotency_key=idempotency_key
        ).first()
        if existing:
            if (existing.file_sha256, existing.mapping_sha256) != (parsed.file_sha256, parsed.mapping_sha256):
                raise IdempotencyConflict()
            return existing

    return InventoryImport.objects.create(
        tenant_id=ctx.tenant.id,
        submitted_by=ctx.user,
        idempotency_key=idempotency_key,
        file_name=file_name[:255],
        file_size=len(data),
        file_sha256=parsed.file_sha256,
        source_bytes=data,
        mapping=mapping,
        mapping_sha256=parsed.mapping_sha256,
        status=InventoryImport.Status.REJECTED if parsed.file_errors else InventoryImport.Status.PREVIEWED,
        file_errors=parsed.file_errors,
        rows=parsed.rows,
        row_count=len(parsed.rows),
        valid_row_count=len(parsed.valid_rows),
        error_row_count=len(parsed.error_rows),
    )


def request_commit(
    ctx: TenantContext,
    import_id,
    *,
    expected_file_sha256: str,
    expected_mapping_sha256: str,
    exclude_invalid_rows: bool = False,
):
    """Validate a commit request and enqueue the one durable commit job for this import (T06).

    Runs inside the caller's transaction (the idempotency record), so the job exists if and only
    if the request is recorded. The worker applies the rows with `commit_import`.
    """
    from jobs.models import Job
    from jobs.payloads import commit_dedupe_key
    from jobs.queue import enqueue

    require_role(ctx, Role.OPERATOR)
    staged = get_scoped_or_404(InventoryImport.objects.select_for_update(), ctx, import_id)
    existing = Job.objects.filter(dedupe_key=commit_dedupe_key(staged.id)).first()
    if expected_file_sha256 != staged.file_sha256 or expected_mapping_sha256 != staged.mapping_sha256:
        raise ImportConflict("The file or column mapping differs from the preview.")
    if staged.status == InventoryImport.Status.COMMITTED:
        return staged, existing
    if staged.status != InventoryImport.Status.PREVIEWED:
        raise ImportConflict("This import was rejected at preview and cannot be committed.")
    if any(row["errors"] for row in staged.rows) and not exclude_invalid_rows:
        raise ImportHasRowErrors()
    if existing is not None:
        if existing.status in (existing.Status.DEAD, existing.Status.CANCELLED):
            raise ImportConflict(
                f"The earlier commit job stopped ({existing.last_error_code or existing.status}). "
                "An operator can retry it."
            )
        if bool(existing.payload.get("exclude_invalid_rows")) != exclude_invalid_rows:
            raise ImportConflict("A commit with different row options is already in progress.")
        return staged, existing
    job, _ = enqueue(
        "inventory.commit_import",
        {
            "import_id": str(staged.id),
            "expected_file_sha256": expected_file_sha256,
            "expected_mapping_sha256": expected_mapping_sha256,
            "exclude_invalid_rows": exclude_invalid_rows,
        },
        tenant=ctx.tenant,
        actor=ctx.user,
        dedupe_key=commit_dedupe_key(staged.id),
        priority=10,
    )
    return staged, job


def commit_import(
    ctx: TenantContext,
    import_id,
    *,
    expected_file_sha256: str,
    expected_mapping_sha256: str,
    exclude_invalid_rows: bool = False,
) -> dict:
    """Apply a previewed import once. Replaying a committed import returns its recorded summary."""
    require_role(ctx, Role.OPERATOR)
    with transaction.atomic():
        # Per-tenant import lock (§7.6): concurrent commits for one tenant are serialized.
        Tenant.objects.select_for_update().get(pk=ctx.tenant.id)
        staged = get_scoped_or_404(InventoryImport.objects.select_for_update(), ctx, import_id)

        if staged.status == InventoryImport.Status.COMMITTED:
            return {**staged.commit_summary, "replayed": True}
        if staged.status != InventoryImport.Status.PREVIEWED:
            raise ImportConflict("This import was rejected at preview and cannot be committed.")
        if expected_file_sha256 != staged.file_sha256 or expected_mapping_sha256 != staged.mapping_sha256:
            raise ImportConflict("The file or column mapping differs from the preview.")
        if hashlib.sha256(bytes(staged.source_bytes)).hexdigest() != staged.file_sha256:
            raise ImportConflict("The stored file no longer matches its recorded hash.")

        invalid = [row for row in staged.rows if row["errors"]]
        if invalid and not exclude_invalid_rows:
            raise ImportHasRowErrors()

        summary = {"items_created": 0, "revisions_created": 0, "unchanged": 0, "excluded_rows": []}
        for row in staged.rows:
            if row["errors"]:
                summary["excluded_rows"].append({"row_number": row["row_number"], "errors": row["errors"]})
                continue
            _apply_row(ctx, staged, row, summary)

        staged.status = InventoryImport.Status.COMMITTED
        staged.excluded_rows = summary["excluded_rows"]
        staged.commit_summary = summary
        staged.committed_by = ctx.user
        staged.committed_at = timezone.now()
        staged.save()
    return {**summary, "replayed": False}


def _apply_row(ctx, staged, row, summary):
    values = row["values"]
    facts = {
        "product_name": values["product_name"],
        "quantity": int(values["quantity"].strip()),
        "location": values["location"],
        "brand_raw": values.get("brand"),
        "model_raw": values.get("model"),
        "alternate_model_raw": values.get("alternate_model"),
        "serial_raw": values.get("serial"),
        "date_code_raw": values.get("date_code"),
        "lot_code_raw": values.get("lot_code"),
        "upc_raw": values.get("upc"),
        "sku_raw": values.get("sku"),
        "observed_at_raw": values.get("observed_at"),
    }
    content_hash = canonical_sha256(facts)

    item, created = InventoryItem.objects.select_for_update().get_or_create(
        tenant_id=ctx.tenant.id, external_id=values["external_id"]
    )
    summary["items_created"] += int(created)
    current = item.current_revision
    if current is not None and current.content_hash == content_hash:
        summary["unchanged"] += 1
        return

    revision = InventoryRevision.objects.create(
        tenant_id=ctx.tenant.id,
        item=item,
        revision=(current.revision + 1) if current else 1,
        content_hash=content_hash,
        brand_norm=normalize_identifier(facts["brand_raw"]),
        model_norm=normalize_identifier(facts["model_raw"]),
        alternate_model_norm=normalize_identifier(facts["alternate_model_raw"]),
        upc_norm=normalize_identifier(facts["upc_raw"]),
        raw_row=row["raw"],
        source_import=staged,
        source_row_number=row["row_number"],
        created_by=ctx.user,
        **facts,
    )
    item.current_revision = revision
    item.save(update_fields=["current_revision", "updated_at"])
    summary["revisions_created"] += 1

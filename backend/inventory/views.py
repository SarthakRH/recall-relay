"""Inventory import endpoints for the browser path (master guide §7.3, §7.6).

Views only translate HTTP. Authorization, scope and business rules live in services.
"""

import json
import re

from rest_framework import serializers, status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response

from accounts.models import Role
from common.idempotency import run_idempotent
from common.views import TenantScopedAPIView
from inventory.csv_import import MAX_FILE_BYTES, TARGET_FIELDS, parse_inventory_csv
from inventory.selectors import get_import
from inventory.services import create_import, request_commit
from jobs.models import Job
from jobs.payloads import commit_dedupe_key, job_payload, screening_dedupe_key

# Header names recognized when suggesting a mapping. The operator reviews every suggestion.
MAPPING_ALIASES: dict[str, tuple[str, ...]] = {
    "external_id": ("external_id", "internal_sku", "item_id", "stock_id"),
    "product_name": ("product_name", "product", "name", "description"),
    "quantity": ("quantity", "qty", "on_hand"),
    "location": ("location", "bin", "shelf"),
    "brand": ("brand", "brand_on_record", "manufacturer"),
    "model": ("model", "label_model", "model_number"),
    "alternate_model": ("alternate_model", "supplier_invoice_model", "invoice_model"),
    "serial": ("serial", "serial_number"),
    "date_code": ("date_code",),
    "lot_code": ("lot_code", "lot"),
    "upc": ("upc", "barcode"),
    "sku": ("sku", "internal_sku"),
    "observed_at": ("observed_at", "received_date", "received_at"),
}
UNSAFE_FILENAME = re.compile(r"[^\w .()\-]")


class PayloadTooLarge(APIException):
    status_code = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    default_detail = f"The file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MiB."
    default_code = "payload_too_large"


def _read_upload(request) -> tuple[str, bytes]:
    upload = request.FILES.get("file")
    if upload is None:
        raise ValidationError({"file": ["Choose a CSV file to upload."]})
    if upload.size > MAX_FILE_BYTES:
        raise PayloadTooLarge()
    name = UNSAFE_FILENAME.sub("_", (upload.name or "upload.csv").replace("\\", "/").rsplit("/", 1)[-1])[:255]
    return name or "upload.csv", upload.read(MAX_FILE_BYTES + 1)


def suggest_mapping(header: list[str]) -> dict[str, str]:
    lowered = {column.strip().lower(): column for column in header}
    suggestion = {}
    for target, aliases in MAPPING_ALIASES.items():
        match = next((lowered[alias] for alias in aliases if alias in lowered), None)
        if match is not None:
            suggestion[target] = match
    return suggestion


def import_payload(staged) -> dict:
    return {
        "id": str(staged.id),
        "status": staged.status,
        "file_name": staged.file_name,
        "file_size": staged.file_size,
        "file_sha256": staged.file_sha256,
        "mapping": staged.mapping,
        "mapping_sha256": staged.mapping_sha256,
        "file_errors": staged.file_errors,
        "row_count": staged.row_count,
        "valid_row_count": staged.valid_row_count,
        "error_row_count": staged.error_row_count,
        "rows": [
            {
                "row_number": row["row_number"],
                "values": row["values"],
                "errors": row["errors"],
                "warnings": row["warnings"],
                "data_origin": (row["raw"] or {}).get("data_origin"),
            }
            for row in staged.rows
        ],
        "commit_summary": staged.commit_summary,
        "committed_at": staged.committed_at.isoformat() if staged.committed_at else None,
        "created_at": staged.created_at.isoformat(),
        "commit_job": job_payload(Job.objects.filter(dedupe_key=commit_dedupe_key(staged.id)).first()),
        "screening_job": job_payload(Job.objects.filter(dedupe_key=screening_dedupe_key(staged.id)).first()),
    }


class ImportInspectView(TenantScopedAPIView):
    """Read the header and suggest a mapping. Nothing is stored."""

    required_role = Role.OPERATOR
    parser_classes = [MultiPartParser]

    def post(self, request):
        _, data = _read_upload(request)
        parsed = parse_inventory_csv(data, {})
        header_errors = [e for e in parsed.file_errors if not e.startswith("Mapping is missing")]
        return Response(
            {
                "header": parsed.header,
                "suggested_mapping": suggest_mapping(parsed.header),
                "file_errors": header_errors,
                "target_fields": list(TARGET_FIELDS),
                "required_fields": ["external_id", "product_name", "quantity", "location"],
            }
        )


class ImportCreateView(TenantScopedAPIView):
    required_role = Role.OPERATOR
    parser_classes = [MultiPartParser]

    def post(self, request):
        file_name, data = _read_upload(request)
        try:
            mapping = json.loads(request.data.get("mapping") or "")
        except json.JSONDecodeError as exc:
            raise ValidationError({"mapping": ["Mapping must be a JSON object."]}) from exc
        staged = create_import(
            self.tenant_ctx,
            file_name=file_name,
            data=data,
            mapping=mapping,
            idempotency_key=request.headers.get("Idempotency-Key") or None,
        )
        return Response(import_payload(staged), status=status.HTTP_201_CREATED)


class ImportDetailView(TenantScopedAPIView):
    required_role = Role.OPERATOR

    def get(self, request, import_id):
        return Response(import_payload(get_import(self.tenant_ctx, import_id)))


class CommitSerializer(serializers.Serializer):
    expected_file_sha256 = serializers.RegexField(r"^[0-9a-f]{64}$")
    expected_mapping_sha256 = serializers.RegexField(r"^[0-9a-f]{64}$")
    exclude_invalid_rows = serializers.BooleanField(default=False)


class ImportCommitView(TenantScopedAPIView):
    required_role = Role.OPERATOR
    parser_classes = [JSONParser]

    def post(self, request, import_id):
        body = CommitSerializer(data=request.data)
        body.is_valid(raise_exception=True)

        def handler():
            # T06: validate and enqueue in this transaction; the worker applies the rows (202 and poll).
            staged, job = request_commit(self.tenant_ctx, import_id, **body.validated_data)
            return status.HTTP_202_ACCEPTED, {"import": import_payload(staged), "job": job_payload(job)}

        return run_idempotent(self.tenant_ctx, request, f"inventory.import.commit:{import_id}", handler)

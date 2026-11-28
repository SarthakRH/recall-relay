"""Private photo upload and verified content endpoints."""

from django.conf import settings
from django.http import HttpResponse
from rest_framework import serializers, status
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response

from cases.detail import case_detail
from cases.models import Evidence
from cases.photo_attach import MAX_CAPTION, attach_photo_evidence
from cases.photo_evidence import list_photos, photo_status, read_ready_photo
from cases.photo_retry import MAX_REASON, retry_photo_processing
from cases.photo_upload import BoundedPhotoUploadHandler, authorize_photo_upload, upload_pending_photo
from cases.selectors import get_case
from common.idempotency import run_idempotent
from common.storage import LocalStorage
from common.views import TenantScopedAPIView


def get_photo_storage():
    """Local MVP adapter; staging backend selection is a later T08 step."""
    return LocalStorage(settings.REPO_ROOT / ".local-storage" / "evidence")


def get_quarantine_storage():
    """Raw uploads never share the sanitized derivative directory."""
    return LocalStorage(settings.REPO_ROOT / ".local-storage" / "photo-quarantine")


class PhotoUploadView(TenantScopedAPIView):
    parser_classes = [MultiPartParser]

    def get(self, request, case_id):
        return Response(list_photos(self.tenant_ctx, case_id, request))

    def post(self, request, case_id):
        # Authorize before multipart parsing or creating a quarantine directory.
        authorize_photo_upload(self.tenant_ctx, case_id)
        request._request.upload_handlers.insert(0, BoundedPhotoUploadHandler(request._request))
        photo = upload_pending_photo(
            self.tenant_ctx, case_id, request.data.get("photo"), get_quarantine_storage()
        )
        return Response({"photo_id": str(photo.pk), "status": photo.status}, status=201)


class PhotoContentView(TenantScopedAPIView):
    def get(self, request, case_id, photo_id):
        content, media_type = read_ready_photo(self.tenant_ctx, case_id, photo_id, get_photo_storage())
        extension = "jpg" if media_type == "image/jpeg" else "png"
        response = HttpResponse(content, content_type=media_type)
        response["Content-Disposition"] = f'attachment; filename="evidence-photo.{extension}"'
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class PhotoStatusView(TenantScopedAPIView):
    def get(self, request, case_id, photo_id):
        return Response(photo_status(self.tenant_ctx, case_id, photo_id))


class AttachPhotoBody(serializers.Serializer):
    expected_version = serializers.IntegerField(min_value=1)
    caption = serializers.CharField(max_length=MAX_CAPTION, trim_whitespace=False)
    origin = serializers.ChoiceField(choices=Evidence.Origin.choices)
    origin_note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    captured_at = serializers.DateTimeField(required=False, allow_null=True, default=None)


class PhotoAttachView(TenantScopedAPIView):
    parser_classes = [JSONParser]

    def post(self, request, case_id, photo_id):
        body = AttachPhotoBody(data=request.data)
        body.is_valid(raise_exception=True)

        def handler():
            evidence = attach_photo_evidence(
                self.tenant_ctx,
                case_id,
                photo_id,
                storage=get_photo_storage(),
                request_id=getattr(request, "request_id", ""),
                **body.validated_data,
            )
            detail = case_detail(self.tenant_ctx, get_case(self.tenant_ctx, case_id))
            return status.HTTP_201_CREATED, {"evidence_id": str(evidence.id), "case": detail}

        return run_idempotent(self.tenant_ctx, request, f"cases.photo_evidence:{case_id}:{photo_id}", handler)


class RetryPhotoBody(serializers.Serializer):
    reason = serializers.CharField(max_length=MAX_REASON)


class PhotoRetryView(TenantScopedAPIView):
    parser_classes = [JSONParser]

    def post(self, request, case_id, photo_id):
        body = RetryPhotoBody(data=request.data)
        body.is_valid(raise_exception=True)

        def handler():
            retry_photo_processing(
                self.tenant_ctx,
                case_id,
                photo_id,
                reason=body.validated_data["reason"],
                request_id=getattr(request, "request_id", ""),
            )
            return status.HTTP_202_ACCEPTED, photo_status(self.tenant_ctx, case_id, photo_id)

        return run_idempotent(self.tenant_ctx, request, f"cases.photo_retry:{case_id}:{photo_id}", handler)

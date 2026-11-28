"""Standard API error shape and status mapping (master guide §7.4)."""

from rest_framework import exceptions, status
from rest_framework.views import exception_handler

RETRYABLE_STATUSES = {status.HTTP_429_TOO_MANY_REQUESTS, status.HTTP_503_SERVICE_UNAVAILABLE}


def api_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None  # Unhandled errors fall through to Django's generic 500; no stack trace in JSON.

    # DRF's session auth answers unauthenticated requests with 403; the contract requires 401.
    if isinstance(exc, exceptions.NotAuthenticated | exceptions.AuthenticationFailed):
        response.status_code = status.HTTP_401_UNAUTHORIZED

    request = context.get("request")
    detail = response.data
    if isinstance(exc, exceptions.APIException):
        codes = exc.get_codes()
        code = codes if isinstance(codes, str) else "invalid"
        message = detail.get("detail", "Invalid request.") if isinstance(detail, dict) else "Invalid request."
        details = {} if isinstance(codes, str) else {"fields": detail}
    else:
        code, message, details = "error", "Request failed.", {}

    response.data = {
        "error": {
            "code": str(code).upper(),
            "message": str(message),
            "request_id": getattr(request, "request_id", None),
            "retryable": response.status_code in RETRYABLE_STATUSES,
            "details": details,
        }
    }
    return response

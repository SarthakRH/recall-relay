import re
import time
import uuid

from django.contrib.auth import logout
from django.utils.deprecation import MiddlewareMixin

SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class RequestIDMiddleware:
    """Accept a bounded, safe client correlation ID or generate one; echo it in X-Request-ID."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        supplied = request.headers.get("X-Request-ID", "")
        request.request_id = supplied if SAFE_REQUEST_ID.fullmatch(supplied) else str(uuid.uuid4())
        response = self.get_response(request)
        response["X-Request-ID"] = request.request_id
        return response


class SessionExpiryMiddleware(MiddlewareMixin):
    def process_request(self, request):
        if not request.user.is_authenticated:
            return None

        now = time.time()
        session = request.session

        login_time = session.get('login_time')
        last_activity = session.get('last_activity')

        if not login_time or not last_activity:
            session['login_time'] = now
            session['last_activity'] = now
            return None

        # Absolute limit: 8 hours
        if now - login_time > 8 * 3600:
            logout(request)
            return None

        # Idle limit: 30 minutes
        if now - last_activity > 30 * 60:
            logout(request)
            return None

        session['last_activity'] = now
        return None

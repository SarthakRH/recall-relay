import hashlib
import time
from base64 import b32encode

from django.contrib.auth import authenticate, login, logout
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django_otp import login as otp_login
from django_otp.plugins.otp_totp.models import TOTPDevice
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import APIException, NotFound, PermissionDenied
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts import mfa, services
from accounts.models import AttemptLimit, Membership, Role, normalize_email_address
from accounts.serializers import (
    InvitationAcceptSerializer,
    InvitationCreateSerializer,
    LoginSerializer,
    MemberUpdateSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    SelectTenantSerializer,
    member_detail,
    membership_summary,
)
from common.pagination import paginate
from common.scoping import (
    SESSION_TENANT_KEY,
    active_memberships_for,
    get_active_membership,
    get_scoped_or_404,
    scope_to_tenant,
)
from common.views import TenantScopedAPIView


def check_recent_mfa(request, action_description: str = "this action"):
    """Require verified MFA and recent reauthentication (within 5 minutes) for privileged operations."""
    if not getattr(request.user, "is_verified", lambda: False)():
        raise PermissionDenied(
            f"MFA verification required for {action_description}.",
            code="mfa_required",
        )
    login_age = time.time() - request.session.get("login_time", 0)
    mfa_age = time.time() - request.session.get("mfa_time", 0)
    if login_age > 300 or mfa_age > 300:
        raise PermissionDenied(
            f"Recent password and MFA verification (within 5 minutes) required for {action_description}.",
            code="reauthentication_required",
        )


def login_attempt_key(email: str) -> str:
    """Per-account login limit key: case variants share it, and no address is stored in clear."""
    digest = hashlib.sha256(normalize_email_address(email).encode()).hexdigest()
    return f"login:{digest}"


def mfa_attempt_key(user) -> str:
    """One MFA limit per user, shared by enrollment confirmation and verification."""
    return f"mfa:{user.pk}"


class InvalidCredentials(APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "Invalid email or password."
    default_code = "invalid_credentials"


def me_payload(request) -> dict:
    memberships = list(active_memberships_for(request.user))
    selected = request.session.get(SESSION_TENANT_KEY)
    if selected and not any(str(m.tenant_id) == selected for m in memberships):
        request.session.pop(SESSION_TENANT_KEY, None)
        selected = None
    is_mfa_verified = getattr(request.user, "is_verified", lambda: False)()
    return {
        "user": {"id": str(request.user.pk), "email": request.user.email},
        "memberships": [membership_summary(m) for m in memberships],
        "selected_tenant_id": selected,
        "mfa_verified": bool(is_mfa_verified),
    }


@method_decorator(never_cache, name="dispatch")
class CsrfTokenView(APIView):
    """Sets the CSRF cookie. The token is also returned for the X-CSRFToken header."""

    authentication_classes: list = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({"csrf_token": get_token(request)})


@method_decorator(never_cache, name="dispatch")
class LoginView(APIView):
    """Email/password login. CSRF is enforced even though the caller is anonymous (§7.2)."""

    authentication_classes: list = []
    permission_classes = [AllowAny]

    def post(self, request):
        SessionAuthentication().enforce_csrf(request)
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        key = login_attempt_key(serializer.validated_data["email"])
        # Reserve the attempt before checking the password (atomic across processes). A refusal
        # gives the same answer as a wrong password, so the limit does not reveal valid accounts.
        if not AttemptLimit.admit(key):
            raise InvalidCredentials()

        user = authenticate(
            request._request,
            username=serializer.validated_data["email"],
            password=serializer.validated_data["password"],
        )
        if user is None:
            # One message for unknown email, wrong password and inactive accounts.
            raise InvalidCredentials()
        AttemptLimit.clear(key)
        login(request._request, user)  # Rotates the session key.
        request.user = user  # DRF caches the anonymous user; update both request objects.
        now = time.time()
        request.session["login_time"] = now
        request.session["last_activity"] = now
        memberships = list(active_memberships_for(user))
        if len(memberships) == 1:
            request.session[SESSION_TENANT_KEY] = str(memberships[0].tenant_id)
        return Response(me_payload(request))


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        logout(request._request)  # Flushes the session.
        return Response(status=status.HTTP_204_NO_CONTENT)


@method_decorator(never_cache, name="dispatch")
class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(me_payload(request))


class SelectTenantView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = SelectTenantSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        membership = get_active_membership(request.user, serializer.validated_data["tenant_id"])
        if membership is None:
            raise NotFound()  # Same answer for unknown tenants and tenants without membership.
        request.session[SESSION_TENANT_KEY] = str(membership.tenant_id)
        return Response(me_payload(request))


class CurrentTenantView(TenantScopedAPIView):
    def get(self, request):
        return Response(membership_summary(self.tenant_ctx.membership))


class MemberListView(TenantScopedAPIView):
    required_role = Role.OWNER

    def get(self, request):
        members = scope_to_tenant(Membership.objects.select_related("user"), self.tenant_ctx)
        return Response(paginate(request, members, self.tenant_ctx, scope="members", serialize=member_detail))


class MemberDetailView(TenantScopedAPIView):
    required_role = Role.OWNER

    def get(self, request, membership_id):
        members = Membership.objects.select_related("user")
        membership = get_scoped_or_404(members, self.tenant_ctx, membership_id)
        return Response(member_detail(membership))

    def patch(self, request, membership_id):
        check_recent_mfa(request, "membership revocation")
        serializer = MemberUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data.get("revoked", True):
            membership = services.revoke_membership(self.tenant_ctx, membership_id)
        else:
            members = Membership.objects.select_related("user")
            membership = get_scoped_or_404(members, self.tenant_ctx, membership_id)
        return Response(member_detail(membership))


class InvitationView(TenantScopedAPIView):
    required_role = Role.OWNER

    def post(self, request):
        check_recent_mfa(request, "invitation creation")
        serializer = InvitationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        invitation, _ = services.create_invitation(
            self.tenant_ctx,
            email=serializer.validated_data["email"],
            roles=serializer.validated_data["roles"],
            request_id=getattr(request, "request_id", ""),
        )
        return Response(
            {
                "id": str(invitation.id),
                "email": invitation.email,
                "roles": invitation.roles,
                "expires_at": invitation.expires_at.isoformat(),
            },
            status=status.HTTP_201_CREATED,
        )


@method_decorator(never_cache, name="dispatch")
class InvitationAcceptView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = InvitationAcceptSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user, membership = services.accept_invitation(
            token=serializer.validated_data["token"],
            password=serializer.validated_data.get("password") or None,
            actor=request.user if request.user and request.user.is_authenticated else None,
            request_id=getattr(request, "request_id", ""),
        )
        return Response(
            {
                "message": "Invitation accepted successfully.",
                "user_id": str(user.pk),
                "email": user.email,
                "tenant_id": str(membership.tenant_id),
            },
            status=status.HTTP_200_OK,
        )


@method_decorator(never_cache, name="dispatch")
class PasswordResetRequestView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = services.request_password_reset(
            email=serializer.validated_data["email"],
            request_id=getattr(request, "request_id", ""),
        )
        return Response(result, status=status.HTTP_200_OK)


@method_decorator(never_cache, name="dispatch")
class PasswordResetConfirmView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.confirm_password_reset(
            token=serializer.validated_data["token"],
            new_password=serializer.validated_data["password"],
            request_id=getattr(request, "request_id", ""),
        )
        return Response(
            {"message": "Password has been reset successfully. Please log in with your new password."},
            status=status.HTTP_200_OK,
        )


@method_decorator(never_cache, name="dispatch")
class MfaSetupStartView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from rest_framework.exceptions import PermissionDenied

        if TOTPDevice.objects.filter(user=request.user, confirmed=True).exists():
            if not getattr(request.user, "is_verified", lambda: False)():
                raise PermissionDenied("MFA verification required to replace device.")
            login_age = time.time() - request.session.get("login_time", 0)
            mfa_age = time.time() - request.session.get("mfa_time", 0)
            if login_age > 300 or mfa_age > 300:
                raise PermissionDenied(
                    "Recent password and MFA verification (within 5 minutes) required to replace device."
                )
        TOTPDevice.objects.filter(user=request.user, confirmed=False).delete()
        device = TOTPDevice.objects.create(user=request.user, name="default", confirmed=False)
        return Response({"uri": device.config_url, "secret": b32encode(device.bin_key).decode("ascii")})


class MfaSetupConfirmView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from rest_framework.exceptions import PermissionDenied, ValidationError

        if TOTPDevice.objects.filter(user=request.user, confirmed=True).exists():
            if not getattr(request.user, "is_verified", lambda: False)():
                raise PermissionDenied("MFA verification required to replace device.")
            login_age = time.time() - request.session.get("login_time", 0)
            mfa_age = time.time() - request.session.get("mfa_time", 0)
            if login_age > 300 or mfa_age > 300:
                raise PermissionDenied(
                    "Recent password and MFA verification (within 5 minutes) required to replace device."
                )

        code = request.data.get("code")
        if not code:
            raise ValidationError("Code is required")

        if not TOTPDevice.objects.filter(user=request.user, confirmed=False).exists():
            raise ValidationError("No pending MFA setup found.")

        key = mfa_attempt_key(request.user)
        if not AttemptLimit.admit(key):  # Reserved before the code is checked.
            raise PermissionDenied("Too many failed attempts.")

        # T07: confirm, replace the old factor and issue hashed recovery codes in one transaction.
        activated = mfa.activate_pending_factor(
            request.user, code, request_id=getattr(request, "request_id", "")
        )
        if activated is None:
            raise ValidationError("Invalid code.")
        device, codes = activated

        AttemptLimit.clear(key)
        otp_login(request._request, device)
        request.user.otp_device = device
        request.session.cycle_key()
        request.session["mfa_time"] = time.time()
        request.session["last_activity"] = time.time()
        return Response({"recovery_codes": codes})


class MfaVerifyView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from rest_framework.exceptions import PermissionDenied, ValidationError

        code = request.data.get("code")
        if not code:
            raise ValidationError("Code is required")

        key = mfa_attempt_key(request.user)
        if not AttemptLimit.admit(key):  # Reserved before the code is checked.
            raise PermissionDenied("Too many failed attempts.")

        # T07: the confirmed TOTP factor first, then a single-use hashed recovery code. Plaintext
        # django-otp static tokens are no longer accepted.
        device = None
        # TOTP codes are short digit strings; recovery codes have 16 characters. A recovery code must
        # not count as a failed TOTP attempt (django-otp would throttle the factor).
        if str(code).strip().isdigit() and len(str(code).strip()) <= 8:
            totp_device = TOTPDevice.objects.filter(user=request.user, confirmed=True).first()
            if totp_device is not None and totp_device.verify_token(str(code).strip()):
                device = totp_device
        else:
            device = mfa.redeem_recovery_code(
                request.user, code, request_id=getattr(request, "request_id", "")
            )
        if not device:
            raise ValidationError("Invalid code.")

        AttemptLimit.clear(key)
        otp_login(request._request, device)
        request.user.otp_device = device
        request.session.cycle_key()
        request.session["mfa_time"] = time.time()
        request.session["last_activity"] = time.time()
        payload = me_payload(request)
        payload["mfa_verified"] = True
        return Response(payload)

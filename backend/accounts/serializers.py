from rest_framework import serializers

from accounts.models import Membership


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(max_length=1024, trim_whitespace=False)


class SelectTenantSerializer(serializers.Serializer):
    tenant_id = serializers.UUIDField()


class InvitationCreateSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    roles = serializers.ListField(
        child=serializers.ChoiceField(choices=["operator", "reviewer", "owner"]),
        min_length=1,
    )


class InvitationAcceptSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=255, trim_whitespace=True)
    password = serializers.CharField(
        max_length=1024, trim_whitespace=False, required=False, allow_blank=True, default=""
    )


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)


class PasswordResetConfirmSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=255, trim_whitespace=True)
    password = serializers.CharField(max_length=1024, trim_whitespace=False)


class MemberUpdateSerializer(serializers.Serializer):
    revoked = serializers.BooleanField(required=False, default=True)


def membership_summary(membership: Membership) -> dict:
    tenant = membership.tenant
    return {
        "tenant_id": str(tenant.id),
        "tenant_name": tenant.name,
        "tenant_slug": tenant.slug,
        "tenant_mode": tenant.mode,
        "roles": membership.roles,
    }


def member_detail(membership: Membership) -> dict:
    return {
        "id": str(membership.id),
        "email": membership.user.email,
        "roles": membership.roles,
        "created_at": membership.created_at.isoformat(),
        "revoked_at": membership.revoked_at.isoformat() if membership.revoked_at else None,
    }

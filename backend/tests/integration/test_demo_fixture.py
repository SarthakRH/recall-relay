import pytest
from django.core.management import call_command

from accounts.models import Membership, Tenant, User

pytestmark = pytest.mark.django_db


def test_demo_fixture_loads_two_synthetic_tenants_and_three_users():
    call_command("loaddata", "demo_tenants", verbosity=0)

    tenants = Tenant.objects.all()
    assert tenants.count() == 2
    assert all("SYNTHETIC" in t.name and t.mode == Tenant.Mode.DEMO for t in tenants)
    assert User.objects.count() == 3
    assert Membership.objects.filter(revoked_at__isnull=True).count() == 4
    # No credentials are committed: fixture users cannot log in until a password is set locally.
    assert not any(u.has_usable_password() for u in User.objects.all())
    assert not User.objects.filter(is_staff=True).exists()


def test_demo_fixture_multi_tenant_user_has_distinct_roles():
    call_command("loaddata", "demo_tenants", verbosity=0)

    rows = {
        m.tenant.slug: m.roles
        for m in Membership.objects.select_related("tenant").filter(user__email="north.reviewer@demo.test")
    }
    assert rows == {"demo-north": ["reviewer", "owner"], "demo-south": ["operator"]}

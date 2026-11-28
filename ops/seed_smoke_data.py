import os
import sys
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.core.management import call_command
from accounts.models import Tenant, User, Membership
from common.scoping import TenantContext
from inventory.services import create_import, commit_import
from cases.services import screen_inventory, open_case
from tests.t00 import T00_MAPPING, csv_bytes

TEST_EMAIL = "operator@smoke.test"
TEST_PASSWORD = "test-only-Passphrase-4829"

# 1. Load public CPSC fixture
call_command("load_cpsc_fixture", verbosity=0)

# 2. Create tenant and operator user
tenant, _ = Tenant.objects.get_or_create(name="Smoke Tenant", slug="smoke-tenant")
user, created = User.objects.get_or_create(email=TEST_EMAIL)
user.set_password(TEST_PASSWORD)
user.save()

membership, _ = Membership.objects.get_or_create(
    tenant=tenant,
    user=user,
    defaults={"is_operator": True, "is_reviewer": True, "is_owner": True},
)
ctx = TenantContext(user=user, tenant=tenant, membership=membership)

# 3. Import inventory batch and screen
staged = create_import(ctx, file_name="t00.csv", data=csv_bytes(), mapping=T00_MAPPING)
commit_import(
    ctx,
    staged.id,
    expected_file_sha256=staged.file_sha256,
    expected_mapping_sha256=staged.mapping_sha256,
    exclude_invalid_rows=True,
)

outcome = next(o for o in screen_inventory(ctx) if o.external_id == "0004170")
case, _ = open_case(ctx, outcome.candidates[0].id, reason="Exact listed model")

print(f"SEEDED_SUCCESS case_id={case.id} tenant_slug={tenant.slug}")

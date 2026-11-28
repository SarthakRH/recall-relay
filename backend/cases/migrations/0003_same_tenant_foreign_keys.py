"""Composite foreign keys so candidates and cases stay inside one tenant (master guide §6.1)."""

from django.db import migrations

CONSTRAINTS = [
    ("cases_candidate", "cases_candidate_id_tenant_uniq", "UNIQUE (id, tenant_id)"),
    (
        "cases_candidate",
        "cases_candidate_revision_same_tenant",
        "FOREIGN KEY (inventory_revision_id, tenant_id) REFERENCES inventory_inventoryrevision (id, tenant_id) "
        "DEFERRABLE INITIALLY DEFERRED",
    ),
    (
        "cases_case",
        "cases_case_item_same_tenant",
        "FOREIGN KEY (inventory_item_id, tenant_id) REFERENCES inventory_inventoryitem (id, tenant_id) "
        "DEFERRABLE INITIALLY DEFERRED",
    ),
    (
        "cases_case",
        "cases_case_candidate_same_tenant",
        "FOREIGN KEY (last_candidate_id, tenant_id) REFERENCES cases_candidate (id, tenant_id) "
        "DEFERRABLE INITIALLY DEFERRED",
    ),
    (
        "cases_case",
        "cases_case_screened_rev_same_tenant",
        "FOREIGN KEY (last_screened_inventory_revision_id, tenant_id) "
        "REFERENCES inventory_inventoryrevision (id, tenant_id) DEFERRABLE INITIALLY DEFERRED",
    ),
]


class Migration(migrations.Migration):
    dependencies = [("cases", "0002_initial"), ("inventory", "0002_same_tenant_foreign_keys")]

    operations = [
        migrations.RunSQL(
            sql=f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition};",
            reverse_sql=f"ALTER TABLE {table} DROP CONSTRAINT {name};",
        )
        for table, name, definition in CONSTRAINTS
    ]

"""Composite foreign keys so a child row cannot reference another tenant's parent (master guide §6.1)."""

from django.db import migrations

CONSTRAINTS = [
    ("inventory_inventoryimport", "inventory_import_id_tenant_uniq", "UNIQUE (id, tenant_id)"),
    ("inventory_inventoryitem", "inventory_item_id_tenant_uniq", "UNIQUE (id, tenant_id)"),
    ("inventory_inventoryrevision", "inventory_rev_id_tenant_uniq", "UNIQUE (id, tenant_id)"),
    (
        "inventory_inventoryrevision",
        "inventory_rev_item_same_tenant",
        "FOREIGN KEY (item_id, tenant_id) REFERENCES inventory_inventoryitem (id, tenant_id) "
        "DEFERRABLE INITIALLY DEFERRED",
    ),
    (
        "inventory_inventoryrevision",
        "inventory_rev_import_same_tenant",
        "FOREIGN KEY (source_import_id, tenant_id) REFERENCES inventory_inventoryimport (id, tenant_id) "
        "DEFERRABLE INITIALLY DEFERRED",
    ),
    (
        "inventory_inventoryitem",
        "inventory_item_current_rev_same_tenant",
        "FOREIGN KEY (current_revision_id, tenant_id) REFERENCES inventory_inventoryrevision (id, tenant_id) "
        "DEFERRABLE INITIALLY DEFERRED",
    ),
]


class Migration(migrations.Migration):
    dependencies = [("inventory", "0001_initial")]

    operations = [
        migrations.RunSQL(
            sql=f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition};",
            reverse_sql=f"ALTER TABLE {table} DROP CONSTRAINT {name};",
        )
        for table, name, definition in CONSTRAINTS
    ]

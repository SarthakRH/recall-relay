"""Composite foreign keys so T05 workflow rows stay inside one tenant (master guide §6.1)."""

from django.db import migrations

DEFERRED = "DEFERRABLE INITIALLY DEFERRED"
CONSTRAINTS = [
    ("cases_case", "cases_case_id_tenant_uniq", "UNIQUE (id, tenant_id)"),
    ("cases_evidencetask", "cases_task_id_tenant_uniq", "UNIQUE (id, tenant_id)"),
    ("cases_proposal", "cases_proposal_id_tenant_uniq", "UNIQUE (id, tenant_id)"),
    ("cases_hold", "cases_hold_id_tenant_uniq", "UNIQUE (id, tenant_id)"),
    ("cases_evidence", "cases_evidence_case_same_tenant",
     f"FOREIGN KEY (case_id, tenant_id) REFERENCES cases_case (id, tenant_id) {DEFERRED}"),
    ("cases_evidence", "cases_evidence_task_same_tenant",
     f"FOREIGN KEY (task_id, tenant_id) REFERENCES cases_evidencetask (id, tenant_id) {DEFERRED}"),
    ("cases_evidencetask", "cases_task_case_same_tenant",
     f"FOREIGN KEY (case_id, tenant_id) REFERENCES cases_case (id, tenant_id) {DEFERRED}"),
    ("cases_proposal", "cases_proposal_case_same_tenant",
     f"FOREIGN KEY (case_id, tenant_id) REFERENCES cases_case (id, tenant_id) {DEFERRED}"),
    ("cases_proposal", "cases_proposal_revision_same_tenant",
     f"FOREIGN KEY (inventory_revision_id, tenant_id) REFERENCES inventory_inventoryrevision (id, tenant_id) {DEFERRED}"),
    ("cases_approval", "cases_approval_proposal_same_tenant",
     f"FOREIGN KEY (proposal_id, tenant_id) REFERENCES cases_proposal (id, tenant_id) {DEFERRED}"),
    ("cases_hold", "cases_hold_case_same_tenant",
     f"FOREIGN KEY (case_id, tenant_id) REFERENCES cases_case (id, tenant_id) {DEFERRED}"),
    ("cases_hold", "cases_hold_proposal_same_tenant",
     f"FOREIGN KEY (proposal_id, tenant_id) REFERENCES cases_proposal (id, tenant_id) {DEFERRED}"),
    ("cases_acknowledgement", "cases_ack_hold_same_tenant",
     f"FOREIGN KEY (hold_id, tenant_id) REFERENCES cases_hold (id, tenant_id) {DEFERRED}"),
]


class Migration(migrations.Migration):
    dependencies = [("cases", "0004_case_resolution_case_resolution_reason_and_more")]

    operations = [
        migrations.RunSQL(
            sql=f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition};",
            reverse_sql=f"ALTER TABLE {table} DROP CONSTRAINT {name};",
        )
        for table, name, definition in CONSTRAINTS
    ]

"""Database-level append-only audit and same-tenant case link (master guide §6.2, §6.1).

UPDATE and DELETE raise. TRUNCATE (used only by test-database flushes and future, separately
reviewed tenant deletion in T17) is not affected by row triggers.
"""

from django.db import migrations

FORWARD = """
CREATE FUNCTION audit_event_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_auditevent is append-only';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER audit_event_append_only
    BEFORE UPDATE OR DELETE ON audit_auditevent
    FOR EACH ROW EXECUTE FUNCTION audit_event_append_only();

ALTER TABLE audit_auditevent ADD CONSTRAINT audit_event_case_same_tenant
    FOREIGN KEY (case_id, tenant_id) REFERENCES cases_case (id, tenant_id) DEFERRABLE INITIALLY DEFERRED;
"""

REVERSE = """
ALTER TABLE audit_auditevent DROP CONSTRAINT audit_event_case_same_tenant;
DROP TRIGGER audit_event_append_only ON audit_auditevent;
DROP FUNCTION audit_event_append_only();
"""


class Migration(migrations.Migration):
    dependencies = [("audit", "0001_initial"), ("cases", "0005_workflow_same_tenant_foreign_keys")]

    operations = [migrations.RunSQL(sql=FORWARD, reverse_sql=REVERSE)]

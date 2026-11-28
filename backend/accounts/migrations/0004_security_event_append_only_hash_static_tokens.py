"""Append-only user-level security events (T07).

1. UPDATE and DELETE on accounts_securityevent raise, as audit_auditevent does (audit 0002).
   TRUNCATE (test-database flushes) is not affected by row triggers.
"""

from django.db import migrations

FORWARD = """
CREATE FUNCTION accounts_security_event_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'accounts_securityevent is append-only';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER accounts_security_event_append_only
    BEFORE UPDATE OR DELETE ON accounts_securityevent
    FOR EACH ROW EXECUTE FUNCTION accounts_security_event_append_only();
"""

REVERSE = """
DROP TRIGGER accounts_security_event_append_only ON accounts_securityevent;
DROP FUNCTION accounts_security_event_append_only();
"""



class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0003_recovery_code_security_event"),
    ]

    operations = [
        migrations.RunSQL(sql=FORWARD, reverse_sql=REVERSE),
    ]

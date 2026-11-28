"""T08: accept a ready photo as immutable evidence, with its transformation record."""

import django.db.models.deletion
from django.db import migrations, models

DEFERRED = "DEFERRABLE INITIALLY DEFERRED"


class Migration(migrations.Migration):
    dependencies = [("cases", "0008_photo_processing")]

    operations = [
        migrations.AddField(
            model_name="photoevidence",
            name="transformation",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="evidence",
            name="photo",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="accepted_evidence",
                to="cases.photoevidence",
            ),
        ),
        migrations.AddField(
            model_name="evidence",
            name="photo_provenance",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddConstraint(
            model_name="evidence",
            constraint=models.CheckConstraint(
                condition=(models.Q(kind="text") & models.Q(photo__isnull=True))
                | (models.Q(kind="photo") & models.Q(photo__isnull=False)),
                name="cases_evidence_kind_matches_photo",
            ),
        ),
        # Photo evidence must name a photo of the same case in the same tenant.
        migrations.RunSQL(
            sql=(
                "ALTER TABLE cases_photoevidence ADD CONSTRAINT cases_photo_id_case_tenant_uniq "
                "UNIQUE (id, case_id, tenant_id);"
            ),
            reverse_sql="ALTER TABLE cases_photoevidence DROP CONSTRAINT cases_photo_id_case_tenant_uniq;",
        ),
        migrations.RunSQL(
            sql=(
                "ALTER TABLE cases_evidence ADD CONSTRAINT cases_evidence_photo_same_case "
                "FOREIGN KEY (photo_id, case_id, tenant_id) "
                f"REFERENCES cases_photoevidence (id, case_id, tenant_id) {DEFERRED};"
            ),
            reverse_sql="ALTER TABLE cases_evidence DROP CONSTRAINT cases_evidence_photo_same_case;",
        ),
    ]

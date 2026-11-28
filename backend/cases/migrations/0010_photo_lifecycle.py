"""T08: timestamps for failed photos and for objects removed by retention-safe cleanup."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("cases", "0009_photo_accepted_evidence")]

    operations = [
        migrations.AddField(
            model_name="photoevidence",
            name="failed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="photoevidence",
            name="quarantine_deleted_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="photoderivativeobject",
            name="deleted_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]

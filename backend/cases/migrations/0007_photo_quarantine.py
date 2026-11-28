from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("cases", "0006_photo_evidence")]

    operations = [
        migrations.AddField(model_name="photoevidence", name="quarantine_key", field=models.CharField(blank=True, max_length=40)),
        migrations.AddField(model_name="photoevidence", name="quarantine_size", field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name="photoevidence", name="quarantine_sha256", field=models.CharField(blank=True, max_length=64)),
        migrations.AddField(model_name="photoevidence", name="quarantine_version_id", field=models.CharField(blank=True, max_length=255)),
        migrations.AlterField(model_name="photoevidence", name="object_key", field=models.CharField(blank=True, max_length=40)),
        migrations.AlterField(model_name="photoevidence", name="object_size", field=models.PositiveIntegerField(default=0)),
        migrations.AlterField(model_name="photoevidence", name="object_sha256", field=models.CharField(blank=True, max_length=64)),
    ]

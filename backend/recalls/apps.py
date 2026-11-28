from django.apps import AppConfig


class RecallsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "recalls"

    def ready(self):
        from recalls import feed_jobs  # noqa: F401  Registers the CPSC feed job kinds.

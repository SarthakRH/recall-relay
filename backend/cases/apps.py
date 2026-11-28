from django.apps import AppConfig


class CasesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "cases"

    def ready(self):
        from cases import (
            photo_processing,  # noqa: F401  Registers the photo-processing job kind.
            rescreen,  # noqa: F401  Trusted revision propagation jobs.
        )

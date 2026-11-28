from django.apps import AppConfig


class AssistantConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "assistant"

    def ready(self):
        from assistant import agent  # noqa: F401  Registers the T12 Case Assistant job kind.

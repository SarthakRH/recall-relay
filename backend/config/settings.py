"""Django settings for Recall Relay.

Values come from the process environment. In local development, the repository's
`.env` is loaded explicitly; real environment variables take precedence over it.
"""

import json
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

from config.env import env_bool, env_list, validate_environment

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BASE_DIR.parent

if not env_bool(os.environ.get("DISABLE_DOTENV", "false")):
    load_dotenv(REPO_ROOT / ".env", override=False)

_errors = validate_environment(os.environ)
if _errors:
    raise ImproperlyConfigured("Invalid environment configuration: " + "; ".join(_errors))

APP_ENV = os.environ.get("APP_ENV", "local")
APP_MODE = os.environ.get("APP_MODE", "demo")

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]

# Read-only assistant prototype (ADR-0003, proposed). Off by default. The OpenRouter key is
# not loaded here; the client reads it from the environment only when it sends a request.
AI_ENABLED = env_bool(os.environ.get("AI_ENABLED"))
# Opt-in 6-hourly CPSC refresh schedule (T09). Off unless explicitly enabled.
CPSC_SCHEDULE_ENABLED = env_bool(os.environ.get("CPSC_SCHEDULE_ENABLED"))
AI_ASSISTANT_MODEL = os.environ.get("OPENROUTER_PRIMARY_MODEL", "google/gemini-2.5-flash-lite")
AI_RUN_LIMIT_USD = os.environ.get("AI_RUN_LIMIT_USD", "0.05")
# These are configured ceilings, never statements of account balance.
AI_MONTHLY_SYSTEM_LIMIT_USD = os.environ.get("AI_MONTHLY_SYSTEM_LIMIT_USD", "10")
AI_MONTHLY_TENANT_LIMIT_USD = os.environ.get("AI_MONTHLY_TENANT_LIMIT_USD", "2")
AI_DAILY_USER_LIMIT_USD = os.environ.get("AI_DAILY_USER_LIMIT_USD", "0.25")
AI_MAX_MODEL_ATTEMPTS_PER_RUN = min(5, max(1, int(os.environ.get("AI_MAX_MODEL_ATTEMPTS_PER_RUN", "5"))))
# Read-only tool trial (T12). Off by default. Any value other than an explicit false word turns it ON
# (fail closed): the assistant may then expose and execute only the fixed read tools in
# assistant.agent_tools.TRIAL_READ_TOOLS. There is no list to misconfigure.
AI_TOOL_TRIAL_MODE = os.environ.get("AI_TOOL_TRIAL_MODE", "").strip().lower() not in (
    "",
    "0",
    "false",
    "no",
    "off",
)
AI_MAX_CONCURRENT_RUNS = max(1, int(os.environ.get("AI_MAX_CONCURRENT_RUNS", "2")))
AI_MAX_CONCURRENT_RUNS_PER_TENANT = max(1, int(os.environ.get("AI_MAX_CONCURRENT_RUNS_PER_TENANT", "1")))
# Operator-approved local snapshot. No approval is fabricated from the historical guide.
# Unset/stale/unknown snapshots disable dispatch; changing a prompt cannot alter policy.
AI_PRICE_SNAPSHOT = json.loads(os.environ.get("AI_PRICE_SNAPSHOT_JSON", "{}"))
DEBUG = env_bool(os.environ.get("DJANGO_DEBUG"))
ALLOWED_HOSTS = env_list(os.environ.get("DJANGO_ALLOWED_HOSTS"))
CSRF_TRUSTED_ORIGINS = env_list(os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS"))

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "accounts",
    "common",
    "inventory",
    "recalls",
    "cases",
    "audit",
    "assistant",
    "jobs",
    "notifications",
    "evaluation",
]

MIDDLEWARE = [
    "common.middleware.RequestIDMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "common.middleware.SessionExpiryMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        # 127.0.0.1, not localhost: on Windows localhost may try ::1 first, which Compose does not bind.
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("DB_PORT", "5432"),
        "NAME": os.environ.get("DB_NAME", "recallrelay"),
        "USER": os.environ.get("DB_USER", "recallrelay_app"),
        "PASSWORD": os.environ["DB_PASSWORD"],
        "OPTIONS": {"connect_timeout": 10},
    }
}

# Created before the first migration (master guide §5.4, T01).
AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.locmem.EmailBackend")
ACCOUNT_EMAIL_LOCAL_DIRECTORY = os.environ.get("ACCOUNT_EMAIL_LOCAL_DIRECTORY", "")
APP_ORIGIN = os.environ.get("APP_ORIGIN", "http://localhost:5173").rstrip("/")

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "EXCEPTION_HANDLER": "common.errors.api_exception_handler",
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
}

SESSION_COOKIE_SECURE = env_bool(os.environ.get("SESSION_COOKIE_SECURE"))
CSRF_COOKIE_SECURE = env_bool(os.environ.get("CSRF_COOKIE_SECURE"))
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
}

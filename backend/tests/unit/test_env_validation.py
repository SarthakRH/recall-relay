import os
import subprocess
import sys
from pathlib import Path

import pytest

from config.env import env_bool, validate_environment

BACKEND_DIR = Path(__file__).resolve().parents[2]

VALID_PRODUCTION = {
    "APP_ENV": "production",
    "APP_MODE": "live",
    "APP_ORIGIN": "https://app.example.test",
    "DJANGO_DEBUG": "false",
    "DJANGO_SECRET_KEY": "k" * 64,
    "DJANGO_ALLOWED_HOSTS": "app.example.test",
    "DB_PASSWORD": "db-password-value",
    "STORAGE_BACKEND": "s3",
    "SESSION_COOKIE_SECURE": "true",
    "CSRF_COOKIE_SECURE": "true",
}


def test_valid_production_environment_passes():
    assert validate_environment(VALID_PRODUCTION) == []


def test_local_development_allows_debug_and_local_storage():
    env = {"APP_ENV": "local", "DJANGO_DEBUG": "true", "DJANGO_SECRET_KEY": "x", "DB_PASSWORD": "y"}
    assert validate_environment(env) == []


@pytest.mark.parametrize(
    ("override", "expected_fragment"),
    [
        ({"DJANGO_DEBUG": "true"}, "DJANGO_DEBUG"),
        ({"DJANGO_SECRET_KEY": ""}, "DJANGO_SECRET_KEY is required"),
        ({"DJANGO_SECRET_KEY": "change-me" + "k" * 60}, "placeholder"),
        ({"DJANGO_SECRET_KEY": "short"}, "too short"),
        ({"DJANGO_ALLOWED_HOSTS": "*"}, "wildcards"),
        ({"DJANGO_ALLOWED_HOSTS": ""}, "exact hosts"),
        ({"STORAGE_BACKEND": "local"}, "STORAGE_BACKEND"),
        ({"APP_MODE": "demo"}, "APP_MODE=demo"),
        ({"APP_ORIGIN": "http://app.example.test"}, "https"),
        ({"SESSION_COOKIE_SECURE": "false"}, "SESSION_COOKIE_SECURE"),
        ({"DB_PASSWORD": ""}, "DB_PASSWORD"),
    ],
)
def test_invalid_production_settings_are_rejected(override, expected_fragment):
    errors = validate_environment({**VALID_PRODUCTION, **override})
    assert any(expected_fragment in error for error in errors), errors


def test_unknown_app_env_is_rejected():
    errors = validate_environment({**VALID_PRODUCTION, "APP_ENV": "prod"})
    assert any("APP_ENV" in error for error in errors)


def test_env_bool_rejects_ambiguous_values():
    assert env_bool("TRUE") is True
    assert env_bool("", default=True) is True
    with pytest.raises(ValueError):
        env_bool("maybe")


def test_django_refuses_to_start_with_debug_in_production():
    env = {**os.environ, **VALID_PRODUCTION, "DJANGO_DEBUG": "true"}
    result = subprocess.run(
        [sys.executable, "manage.py", "check"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode != 0
    assert "DJANGO_DEBUG must be false" in result.stderr

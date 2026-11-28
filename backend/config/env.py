"""Environment parsing and startup validation (master guide §5.2-5.3).

Kept free of Django imports so it can be unit tested directly.
"""

from collections.abc import Mapping

APP_ENVS = {"local", "test", "staging", "production"}
DEPLOYED_ENVS = {"staging", "production"}
PLACEHOLDER_MARKERS = ("change-me", "changeme", "placeholder", "example", "insecure", "secret-key")
MIN_SECRET_KEY_LENGTH = 50


def env_bool(value: str | None, default: bool = False) -> bool:
    if value is None or value.strip() == "":
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Not a boolean value: {value!r}")


def env_list(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def validate_environment(env: Mapping[str, str]) -> list[str]:
    """Return every configuration error; an empty list means startup may continue."""
    errors: list[str] = []
    app_env = env.get("APP_ENV", "local")
    if app_env not in APP_ENVS:
        errors.append(f"APP_ENV must be one of {sorted(APP_ENVS)}")

    for name in ("DJANGO_DEBUG", "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE", "AI_ENABLED"):
        try:
            env_bool(env.get(name))
        except ValueError:
            errors.append(f"{name} must be true or false")

    secret_key = env.get("DJANGO_SECRET_KEY", "")
    if not secret_key:
        errors.append("DJANGO_SECRET_KEY is required")
    if not env.get("DB_PASSWORD"):
        errors.append("DB_PASSWORD is required")

    if app_env not in DEPLOYED_ENVS:
        return errors

    if _safe_bool(env.get("DJANGO_DEBUG")):
        errors.append("DJANGO_DEBUG must be false outside local development")
    lowered = secret_key.lower()
    if len(secret_key) < MIN_SECRET_KEY_LENGTH or any(m in lowered for m in PLACEHOLDER_MARKERS):
        errors.append("DJANGO_SECRET_KEY looks like a placeholder or is too short")
    hosts = env_list(env.get("DJANGO_ALLOWED_HOSTS"))
    if not hosts or any("*" in host for host in hosts):
        errors.append("DJANGO_ALLOWED_HOSTS must list exact hosts, without wildcards")
    if env.get("STORAGE_BACKEND", "local") == "local":
        errors.append("STORAGE_BACKEND=local is not allowed outside local development")
    if not env.get("APP_ORIGIN", "").startswith("https://"):
        errors.append("APP_ORIGIN must use https outside local development")
    for name in ("SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE"):
        if not _safe_bool(env.get(name)):
            errors.append(f"{name} must be true outside local development")
    if app_env == "production" and env.get("APP_MODE", "demo") == "demo":
        errors.append("APP_MODE=demo is not allowed in production")
    return errors


def _safe_bool(value: str | None) -> bool:
    try:
        return env_bool(value)
    except ValueError:
        return False

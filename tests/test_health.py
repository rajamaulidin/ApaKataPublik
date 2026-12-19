import importlib.util
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured


def _load_settings_module(monkeypatch, env: dict[str, str | None]):
    """Load config/settings.py in an isolated module namespace with controlled env vars."""
    for key in (
        "DJANGO_DEBUG",
        "DJANGO_SECRET_KEY",
        "ALLOWED_HOSTS",
        "CSRF_TRUSTED_ORIGINS",
        "SECURE_SSL_REDIRECT",
        "SECURE_HSTS_SECONDS",
        "SECURE_HSTS_INCLUDE_SUBDOMAINS",
        "SECURE_HSTS_PRELOAD",
        "LOCAL_PAYMENT_SIMULATION",
        "DOKU_BASE_URL",
        "DOKU_PAYMENT_METHOD_TYPES",
        "DATABASE_URL",
        "REDIS_URL",
        "CELERY_TASK_ALWAYS_EAGER",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        if value is not None:
            monkeypatch.setenv(key, value)

    settings_path = Path(__file__).resolve().parent.parent / "config" / "settings.py"
    spec = importlib.util.spec_from_file_location("_test_isolated_settings", settings_path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


@pytest.mark.django_db
def test_healthcheck_returns_ok(client):
    response = client.get("/health/")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["checks"]["database"] == "ok"
    assert payload["checks"]["cache"] == "ok"


def test_celery_app_exported_from_config():
    import config
    from config.celery import app

    assert config.celery_app is app
    assert app.main == "config"


def test_core_settings_defaults():
    from django.conf import settings

    assert settings.TIME_ZONE == "Asia/Jakarta"
    assert settings.USE_TZ is True
    assert settings.LANGUAGE_CODE == "id"
    assert isinstance(settings.PRIVATE_STORAGE_ROOT, Path)
    assert isinstance(settings.STATIC_ROOT, Path)
    assert settings.BASE_DIR / "templates" in settings.TEMPLATES[0]["DIRS"]
    assert settings.CELERY_TIMEZONE == "Asia/Jakarta"


def test_local_fallback_settings_without_database_or_redis_url(monkeypatch):
    mod = _load_settings_module(monkeypatch, {})
    assert mod.DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3"
    assert mod.CACHES["default"]["BACKEND"] == "django.core.cache.backends.locmem.LocMemCache"
    assert "django_ratelimit.E003" in mod.SILENCED_SYSTEM_CHECKS
    assert "django_ratelimit.W001" in mod.SILENCED_SYSTEM_CHECKS


def test_production_env_configures_postgres_and_redis(monkeypatch):
    mod = _load_settings_module(
        monkeypatch,
        {
            "DJANGO_DEBUG": "False",
            "DJANGO_SECRET_KEY": "prod-secret-for-test",
            "ALLOWED_HOSTS": "apakata.id,www.apakata.id",
            "DATABASE_URL": "postgres://apakata:s3cr3t@db:5432/apakata_publik",
            "REDIS_URL": "redis://redis:6379/0",
            "CELERY_TASK_ALWAYS_EAGER": "True",
        },
    )
    assert mod.DEBUG is False
    assert mod.ALLOWED_HOSTS == ["apakata.id", "www.apakata.id"]
    assert mod.DATABASES["default"] == {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "apakata_publik",
        "USER": "apakata",
        "PASSWORD": "s3cr3t",
        "HOST": "db",
        "PORT": "5432",
        "CONN_MAX_AGE": 60,
    }
    assert mod.CACHES["default"] == {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": "redis://redis:6379/0",
    }
    assert mod.CELERY_BROKER_URL == "redis://redis:6379/0"
    assert mod.CELERY_TASK_ALWAYS_EAGER is True
    assert not hasattr(mod, "SILENCED_SYSTEM_CHECKS")


def test_production_without_secret_key_raises(monkeypatch):
    with pytest.raises(ImproperlyConfigured):
        _load_settings_module(monkeypatch, {"DJANGO_DEBUG": "False"})


def test_production_with_empty_secret_key_raises(monkeypatch):
    with pytest.raises(ImproperlyConfigured):
        _load_settings_module(
            monkeypatch,
            {"DJANGO_DEBUG": "False", "DJANGO_SECRET_KEY": ""},
        )


def test_docker_compose_secret_key_has_empty_fallback():
    import yaml

    compose_path = Path(__file__).resolve().parent.parent / "docker-compose.yml"
    compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    for service_name in ("web", "worker", "beat"):
        env = compose["services"][service_name]["environment"]
        assert env["DJANGO_SECRET_KEY"] == "${DJANGO_SECRET_KEY:-}"


def test_requirements_are_exactly_pinned():
    req_path = Path(__file__).resolve().parent.parent / "requirements.txt"
    lines = [
        line.strip()
        for line in req_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert lines
    for line in lines:
        assert "==" in line, f"Expected exact pin (==) in requirements.txt: {line}"


def test_production_https_proxy_csrf_and_secure_cookie_settings(monkeypatch):
    dev_mod = _load_settings_module(monkeypatch, {})
    assert dev_mod.DEBUG is True
    assert dev_mod.CSRF_TRUSTED_ORIGINS == []
    assert not hasattr(dev_mod, "SECURE_PROXY_SSL_HEADER")
    assert not hasattr(dev_mod, "SESSION_COOKIE_SECURE")
    assert not hasattr(dev_mod, "CSRF_COOKIE_SECURE")
    assert not hasattr(dev_mod, "ACCOUNT_DEFAULT_HTTP_PROTOCOL")

    prod_mod = _load_settings_module(
        monkeypatch,
        {
            "DJANGO_DEBUG": "False",
            "DJANGO_SECRET_KEY": "prod-secret",
            "CSRF_TRUSTED_ORIGINS": "https://apakatapublik.id",
            "LOCAL_PAYMENT_SIMULATION": "True",
            "DOKU_BASE_URL": "https://api-sandbox.doku.com",
            "DOKU_PAYMENT_METHOD_TYPES": "VIRTUAL_ACCOUNT_BCA,EMONEY_OVO",
        },
    )
    assert prod_mod.CSRF_TRUSTED_ORIGINS == ["https://apakatapublik.id"]
    assert prod_mod.LOCAL_PAYMENT_SIMULATION is False
    assert prod_mod.DOKU_PAYMENT_METHOD_TYPES == ["QRIS"]

    sandbox_dev_mod = _load_settings_module(
        monkeypatch,
        {
            "DJANGO_DEBUG": "True",
            "DOKU_BASE_URL": "https://api-sandbox.doku.com",
            "DOKU_PAYMENT_METHOD_TYPES": "VIRTUAL_ACCOUNT_BCA, EMONEY_OVO",
        },
    )
    assert sandbox_dev_mod.DOKU_PAYMENT_METHOD_TYPES == ["VIRTUAL_ACCOUNT_BCA", "EMONEY_OVO"]

    live_url_dev_mod = _load_settings_module(
        monkeypatch,
        {
            "DJANGO_DEBUG": "True",
            "DOKU_BASE_URL": "https://api.doku.com",
            "DOKU_PAYMENT_METHOD_TYPES": "VIRTUAL_ACCOUNT_BCA",
        },
    )
    assert live_url_dev_mod.DOKU_PAYMENT_METHOD_TYPES == ["QRIS"]
    assert prod_mod.SECURE_PROXY_SSL_HEADER == ("HTTP_X_FORWARDED_PROTO", "https")
    assert prod_mod.SECURE_SSL_REDIRECT is True
    assert prod_mod.SECURE_HSTS_SECONDS == 31536000
    assert prod_mod.SECURE_HSTS_INCLUDE_SUBDOMAINS is True
    assert prod_mod.SECURE_HSTS_PRELOAD is True
    assert prod_mod.SESSION_COOKIE_SECURE is True
    assert prod_mod.CSRF_COOKIE_SECURE is True
    assert prod_mod.ACCOUNT_DEFAULT_HTTP_PROTOCOL == "https"

    multi_mod = _load_settings_module(
        monkeypatch,
        {
            "DJANGO_DEBUG": "False",
            "DJANGO_SECRET_KEY": "prod-secret",
            "CSRF_TRUSTED_ORIGINS": "https://apakatapublik.id, https://www.apakatapublik.id ",
        },
    )
    assert multi_mod.CSRF_TRUSTED_ORIGINS == [
        "https://apakatapublik.id",
        "https://www.apakatapublik.id",
    ]


def test_dockerignore_excludes_sensitive_and_runtime_artifacts():
    root = Path(__file__).resolve().parent.parent
    dockerignore_path = root / ".dockerignore"
    assert dockerignore_path.is_file(), ".dockerignore must exist at repository root"

    entries = {
        line.strip().rstrip("/")
        for line in dockerignore_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    required_entries = {
        ".git",
        ".venv",
        "venv",
        ".env",
        ".env.*",
        "!.env.example",
        ".worktrees",
        ".superpowers",
        "private_storage",
        "staticfiles",
        "media",
        "model_cache",
        "db.sqlite3*",
        "__pycache__",
        "*.py[cod]",
        ".pytest_cache",
        "celerybeat-schedule*",
    }
    missing = required_entries - entries
    assert not missing, f"Missing .dockerignore exclusions: {sorted(missing)}"


def test_dockerfile_has_multistage_onnx_model_exporter():
    root = Path(__file__).resolve().parent.parent
    dockerfile_text = (root / "Dockerfile").read_text(encoding="utf-8")

    assert "AS model-exporter" in dockerfile_text
    assert "ARG EXPORT_MODEL=true" in dockerfile_text
    assert "optimum[onnxruntime]" in dockerfile_text
    assert "transformers" in dockerfile_text
    assert "scripts/export_onnx_model.py" in dockerfile_text
    assert "w11wo/indonesian-roberta-base-sentiment-classifier" in dockerfile_text
    assert "COPY --from=model-exporter /model_cache /app/model_cache" in dockerfile_text

    # Verify builder stage precedes runtime stage and runtime does not install optimum/torch
    exporter_idx = dockerfile_text.index("AS model-exporter")
    runtime_idx = dockerfile_text.rindex("FROM python:3.12-slim")
    assert exporter_idx < runtime_idx
    runtime_stage = dockerfile_text[runtime_idx:]
    assert "optimum" not in runtime_stage
    assert "torch" not in runtime_stage
    assert "USER appuser" in runtime_stage


def test_docker_compose_and_env_example_production_hardening():
    import yaml

    root = Path(__file__).resolve().parent.parent
    compose = yaml.safe_load((root / "docker-compose.yml").read_text(encoding="utf-8"))

    worker_cmd = compose["services"]["worker"]["command"]
    assert "--concurrency=${CELERY_WORKER_CONCURRENCY:-2}" in worker_cmd

    beat_cmd = compose["services"]["beat"]["command"]
    assert "-s /tmp/celerybeat-schedule" in beat_cmd

    for service_name in ("web", "worker", "beat"):
        env = compose["services"][service_name]["environment"]
        assert env["CSRF_TRUSTED_ORIGINS"] == "${CSRF_TRUSTED_ORIGINS:-}"

    for service_name in ("web", "worker"):
        volumes = compose["services"][service_name]["volumes"]
        assert "model_cache:/app/model_cache" in volumes

    env_example = (root / ".env.example").read_text(encoding="utf-8")
    assert "CSRF_TRUSTED_ORIGINS=" in env_example
    assert "POSTGRES_PASSWORD=" in env_example
    assert "SECURE_HSTS_SECONDS=" in env_example

    db_env = compose["services"]["db"]["environment"]
    assert db_env["POSTGRES_PASSWORD"] == "${POSTGRES_PASSWORD:-apakata_dev_password}"

    prod_compose_path = root / "docker-compose.prod.yml"
    assert prod_compose_path.is_file()
    prod_non_comment_lines = [
        line
        for line in prod_compose_path.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    ]
    prod_body = "\n".join(prod_non_comment_lines)
    assert ".:/app" not in prod_body
    assert "DJANGO_DEBUG: \"False\"" in prod_body
    assert "caddy:" in prod_body
    assert "443:443" in prod_body
    assert "ports: !override []" in prod_body

    caddyfile_path = root / "Caddyfile"
    assert caddyfile_path.is_file()
    caddyfile_text = caddyfile_path.read_text(encoding="utf-8")
    assert "APP_DOMAIN" in caddyfile_text
    assert "reverse_proxy web:8000" in caddyfile_text

    assert (root / "docs" / "DEPLOY_VPS.md").is_file()
    assert "APP_DOMAIN=" in env_example



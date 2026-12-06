import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.core.management import call_command

BASE_DIR = Path(__file__).resolve().parent.parent
PRODUCTION_ENV = {
    "DEBUG": "False",
    "SECRET_KEY": "x7!kP2-production-like-key-for-check-only-9fQz#mV4tL8wR1sN6bY3hJ0",
    "ALLOWED_HOSTS": "example.com",
}


def manage(*args, env):
    """Run manage.py in a fresh process, because settings are read once at startup."""
    return subprocess.run(
        [sys.executable, "manage.py", *args],
        cwd=BASE_DIR,
        env={
            "DATABASE_URL": "postgres://user:pass@localhost:5432/unused",
            **{k: v for k, v in os.environ.items() if k in ("SYSTEMROOT", "PATH", "TEMP")},
            **env,
        },
        capture_output=True,
        text=True,
    )


def test_production_settings_pass_the_deployment_check():
    result = manage("check", "--deploy", "--fail-level", "WARNING", env=PRODUCTION_ENV)

    assert result.returncode == 0, result.stderr


@pytest.mark.skipif((BASE_DIR / ".env").exists(), reason=".env supplies SECRET_KEY locally")
def test_app_refuses_to_start_without_a_secret_key():
    result = manage("check", env={"DEBUG": "False"})

    assert result.returncode != 0
    assert "SECRET_KEY" in result.stderr


@pytest.mark.django_db
def test_models_and_migrations_are_in_sync():
    call_command("makemigrations", "--check", "--dry-run")


def settings_value(name, env):
    result = manage(
        "shell", "-c", f"from django.conf import settings; print(settings.{name})", env=env
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip().splitlines()[-1]


def test_production_without_email_settings_sends_nothing_rather_than_logging_links():
    env = {**PRODUCTION_ENV, "EMAIL_URL": "dummymail://"}

    assert settings_value("EMAIL_ENABLED", env) == "False"


def test_configured_email_counts_as_enabled():
    env = {**PRODUCTION_ENV, "EMAIL_URL": "smtp+tls://user:secret@mail.example:587"}

    assert settings_value("EMAIL_ENABLED", env) == "True"


def test_render_address_is_allowed_automatically():
    env = {**PRODUCTION_ENV, "RENDER_EXTERNAL_HOSTNAME": "app.onrender.com"}

    assert "app.onrender.com" in settings_value("ALLOWED_HOSTS", env)

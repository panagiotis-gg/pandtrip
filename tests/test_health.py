from unittest.mock import patch

import pytest
from django.db import OperationalError, connection


@pytest.mark.django_db
def test_healthz_reports_ok_when_database_is_reachable(client):
    response = client.get("/healthz/")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_healthz_returns_503_without_leaking_details_when_database_is_down(client, caplog):
    with patch("apps.core.views.connection") as mocked:
        mocked.cursor.side_effect = OperationalError("password=secret host=db")
        response = client.get("/healthz/")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert "secret" not in response.content.decode()
    assert "Health check failed" in caplog.text


def test_healthz_rejects_other_methods(client):
    assert client.post("/healthz/").status_code == 405


@pytest.mark.django_db
def test_tests_run_on_postgresql():
    assert connection.vendor == "postgresql"

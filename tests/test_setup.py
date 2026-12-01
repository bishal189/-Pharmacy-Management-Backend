import os
import re
import subprocess
import sys

import pytest
from django.conf import settings
from django.db import DatabaseError, connection


@pytest.mark.django_db
def test_health_uses_postgres(client):
    assert connection.vendor == "postgresql"
    response = client.get("/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


@pytest.mark.django_db
@pytest.mark.parametrize("url", ["/api/docs/", "/api/schema/"])
def test_api_docs_are_available(client, url):
    assert client.get(url).status_code == 200


def test_health_reports_a_database_failure(client, monkeypatch):
    def fail():
        raise DatabaseError("connection refused by 10.0.0.1")

    monkeypatch.setattr(connection, "cursor", fail)
    response = client.get("/health/")
    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "unavailable"}


def run_check(**env):
    """Load the settings in a new process."""
    return subprocess.run(
        [sys.executable, "manage.py", "check"],
        cwd=settings.BASE_DIR, env={**os.environ, **env}, capture_output=True, text=True,
    )  # fmt: skip


@pytest.mark.parametrize("rate", ["0", "13", "13.5", "100"])
def test_valid_tax_rates(rate):
    result = run_check(TAX_RATE_PERCENT=rate)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("rate", ["abc", "", "-1", "100.01", "1.234", "NaN"])
def test_invalid_tax_rates_stop_the_app(rate):
    result = run_check(TAX_RATE_PERCENT=rate)
    assert result.returncode != 0 and "TAX_RATE_PERCENT" in result.stderr


def test_env_example_lists_every_setting():
    source = (settings.BASE_DIR / "config/settings.py").read_text()
    example = (settings.BASE_DIR / ".env.example").read_text()
    used = set(re.findall(r"environ(?:\.get\(|\[)[\"'](\w+)", source))
    documented = set(re.findall(r"^(\w+)=", example, re.M))
    assert used and used <= documented

import pytest
from django.db import connection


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

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from apps.documents.tests.factories import UserFactory

pytestmark = pytest.mark.django_db


def test_health_reports_database_status(anonymous_client: APIClient) -> None:
    response = anonymous_client.get(reverse("v1:health"))

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_token_authentication_flow(anonymous_client: APIClient) -> None:
    user = UserFactory()

    response = anonymous_client.post(
        reverse("v1:auth-token"),
        {"username": user.username, "password": "correct-horse-battery-staple"},
    )

    assert response.status_code == 200
    assert response.json()["token"]


def test_validation_errors_use_error_envelope(anonymous_client: APIClient) -> None:
    response = anonymous_client.post(
        reverse("v1:auth-token"), {"username": "nobody", "password": "wrong"}
    )

    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert "non_field_errors" in body["error"]["details"]


def test_openapi_schema_is_generated(api_client: APIClient) -> None:
    response = api_client.get(reverse("v1:schema"), HTTP_ACCEPT="application/vnd.oai.openapi+json")

    assert response.status_code == 200

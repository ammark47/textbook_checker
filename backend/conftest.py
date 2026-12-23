"""Shared fixtures for Django application, integration, and end-to-end tests.

Django is imported lazily inside fixtures: engine tests run with the pytest-django plugin
disabled (``make test-engine``) and must not import Django when this file is collected.
"""

from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from rest_framework.test import APIClient


@pytest.fixture
def user(db: Any) -> User:
    from apps.documents.tests.factories import UserFactory

    return UserFactory()


@pytest.fixture
def other_user(db: Any) -> User:
    from apps.documents.tests.factories import UserFactory

    return UserFactory()


@pytest.fixture
def api_client(user: User) -> APIClient:
    from rest_framework.test import APIClient

    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def anonymous_client() -> APIClient:
    from rest_framework.test import APIClient

    return APIClient()


@pytest.fixture
def immediate_constraints(db: Any) -> None:
    """Check deferred (composite) foreign keys at statement time inside test transactions."""
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

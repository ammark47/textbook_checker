from collections.abc import Callable
from typing import Any

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from apps.core.models import ProcessingStatus
from apps.documents.models import Document, IngestionRun
from apps.documents.tests.conftest import UploadFactory
from apps.documents.tests.factories import (
    DocumentFactory,
    IngestionRunFactory,
    SectionFactory,
    SucceededIngestionRunFactory,
    TextBlockFactory,
)

pytestmark = pytest.mark.django_db

type Capture = Callable[..., Any]


def _upload(client: APIClient, upload: Any, capture: Capture) -> dict[str, Any]:
    with capture(execute=True):
        response = client.post(reverse("v1:document-list"), {"file": upload}, format="multipart")
    assert response.status_code == 202, response.content
    body: dict[str, Any] = response.json()
    return body


def test_upload_returns_document_and_queued_run(
    api_client: APIClient, make_upload: UploadFactory, django_capture_on_commit_callbacks: Capture
) -> None:
    body = _upload(api_client, make_upload(), django_capture_on_commit_callbacks)

    assert body["document"]["title"] == "textbook"
    assert body["document"]["content_type"] == "application/pdf"
    assert "file" not in body["document"]
    assert body["ingestion_run"]["status"] == ProcessingStatus.QUEUED
    run = IngestionRun.objects.get(pk=body["ingestion_run"]["id"])
    assert run.status == ProcessingStatus.SUCCEEDED

    detail = api_client.get(reverse("v1:document-detail", args=[body["document"]["id"]])).json()
    assert detail["latest_ingestion"]["status"] == ProcessingStatus.SUCCEEDED
    assert detail["latest_ingestion"]["section_count"] > 0


def test_upload_validation_errors_use_error_envelope(
    api_client: APIClient, make_upload: UploadFactory
) -> None:
    response = api_client.post(
        reverse("v1:document-list"), {"file": make_upload(b"hello", "x.pdf")}, format="multipart"
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unsupported_format"

    missing = api_client.post(reverse("v1:document-list"), {}, format="multipart")
    assert missing.status_code == 400
    assert missing.json()["error"]["code"] == "validation_error"


def test_documents_are_scoped_to_their_owner(
    api_client: APIClient, user: Any, other_user: Any
) -> None:
    mine = DocumentFactory(owner=user)
    theirs = DocumentFactory(owner=other_user)

    listing = api_client.get(reverse("v1:document-list")).json()
    assert [item["id"] for item in listing["results"]] == [str(mine.pk)]
    assert listing["count"] == 1

    for name in ("v1:document-detail", "v1:document-ingestions"):
        assert api_client.get(reverse(name, args=[theirs.pk])).status_code == 404
    assert api_client.delete(reverse("v1:document-detail", args=[theirs.pk])).status_code == 404
    assert Document.objects.filter(pk=theirs.pk).exists()


def test_document_list_does_not_query_per_document(
    api_client: APIClient, user: Any, django_assert_max_num_queries: Callable[..., Any]
) -> None:
    for _ in range(5):
        IngestionRunFactory(document=DocumentFactory(owner=user))

    with django_assert_max_num_queries(3):
        response = api_client.get(reverse("v1:document-list"))

    assert response.status_code == 200
    assert all(item["latest_ingestion"] for item in response.json()["results"])


def test_delete_document(api_client: APIClient, user: Any) -> None:
    document = DocumentFactory(owner=user)

    response = api_client.delete(reverse("v1:document-detail", args=[document.pk]))

    assert response.status_code == 204
    assert not Document.objects.exists()


def test_reingestion_returns_existing_active_run(api_client: APIClient, user: Any) -> None:
    document = DocumentFactory(owner=user)
    url = reverse("v1:document-ingestions", args=[document.pk])

    first = api_client.post(url)
    second = api_client.post(url)

    assert first.status_code == 202
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert api_client.get(url).json()["count"] == 1


def test_ingestion_run_detail_is_owner_scoped(
    api_client: APIClient, user: Any, other_user: Any
) -> None:
    mine = IngestionRunFactory(document__owner=user)
    theirs = IngestionRunFactory(document__owner=other_user)

    response = api_client.get(reverse("v1:ingestion-detail", args=[mine.pk]))
    assert response.status_code == 200
    assert response.json()["document_id"] == str(mine.document_id)
    assert "attempt_token" not in response.json()
    assert api_client.get(reverse("v1:ingestion-detail", args=[theirs.pk])).status_code == 404


def test_sections_require_successful_ingestion(api_client: APIClient, user: Any) -> None:
    run = IngestionRunFactory(document__owner=user)

    response = api_client.get(reverse("v1:ingestion-sections", args=[run.pk]))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ingestion_not_ready"


def test_sections_and_paginated_blocks(api_client: APIClient, user: Any) -> None:
    run = SucceededIngestionRunFactory(document__owner=user)
    chapter = SectionFactory(ingestion_run=run, position=0)
    child = SectionFactory(ingestion_run=run, parent=chapter, depth=1, position=1)
    for _ in range(3):
        TextBlockFactory(section=child)

    sections = api_client.get(reverse("v1:ingestion-sections", args=[run.pk])).json()
    assert [item["id"] for item in sections["results"]] == [str(chapter.pk), str(child.pk)]
    assert sections["results"][1]["parent_id"] == str(chapter.pk)

    detail = api_client.get(
        reverse("v1:ingestion-section-detail", args=[run.pk, child.pk]), {"page_size": 2}
    ).json()
    assert detail["section"]["id"] == str(child.pk)
    assert detail["text_blocks"]["count"] == 3
    assert len(detail["text_blocks"]["results"]) == 2
    assert detail["text_blocks"]["next"]


def test_section_from_another_run_is_not_found(
    api_client: APIClient, user: Any, other_user: Any
) -> None:
    run = SucceededIngestionRunFactory(document__owner=user)
    other_run = SucceededIngestionRunFactory(document__owner=user)
    foreign_section = SectionFactory(ingestion_run=other_run)
    their_run = SucceededIngestionRunFactory(document__owner=other_user)
    their_section = SectionFactory(ingestion_run=their_run)

    for run_id, section_id in ((run.pk, foreign_section.pk), (their_run.pk, their_section.pk)):
        response = api_client.get(reverse("v1:ingestion-section-detail", args=[run_id, section_id]))
        assert response.status_code == 404


def test_endpoints_require_authentication(anonymous_client: APIClient) -> None:
    response = anonymous_client.get(reverse("v1:document-list"))

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"

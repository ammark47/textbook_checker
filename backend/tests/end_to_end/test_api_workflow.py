"""The full editorial workflow over HTTP, with token auth and the production task backend:
upload -> ingest -> analyze -> inspect findings, concepts, sections, graph -> review -> delete.
"""

from typing import Any

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from rest_framework.test import APIClient

from apps.analyses.models import AnalysisRun, Finding
from apps.documents.models import Document, TextBlock, get_document_storage
from tests.conftest import RunWorker

pytestmark = [pytest.mark.e2e, pytest.mark.django_db]

PASSWORD = "a-long-unique-passphrase-42"


def _ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.content
    return response.json()


@pytest.fixture
def client() -> APIClient:
    User.objects.create_user("editor", password=PASSWORD)
    anonymous = APIClient()
    token = _ok(
        anonymous.post(
            reverse("v1:auth-token"), {"username": "editor", "password": PASSWORD}, format="json"
        )
    )["token"]
    authenticated = APIClient()
    authenticated.credentials(HTTP_AUTHORIZATION=f"Token {token}")
    return authenticated


def test_editorial_workflow(
    client: APIClient,
    chemistry_docx: bytes,
    run_worker: RunWorker,
    django_capture_on_commit_callbacks: Any,
) -> None:
    upload = SimpleUploadedFile("chemistry.docx", chemistry_docx)
    created = _ok(
        client.post(
            reverse("v1:document-list"),
            {"file": upload, "title": "Chemistry"},
            format="multipart",
        ),
        202,
    )
    document_id = created["document"]["id"]
    assert run_worker() == 1

    ingestion = _ok(
        client.get(reverse("v1:ingestion-detail", args=[created["ingestion_run"]["id"]]))
    )
    assert ingestion["status"] == "SUCCEEDED"
    sections = _ok(client.get(reverse("v1:ingestion-sections", args=[ingestion["id"]])))
    numbers = {item["section_number"] for item in sections["results"]}
    assert {"1", "1.1", "2", "3"} <= numbers

    analyses_url = reverse("v1:document-analyses", args=[document_id])
    queued = _ok(client.post(analyses_url, {"configuration": {}}, format="json"), 202)
    assert run_worker() == 1
    analysis = _ok(client.get(reverse("v1:analysis-detail", args=[queued["id"]])))
    assert analysis["status"] == "SUCCEEDED"
    assert analysis["progress"] == 100
    assert analysis["ingestion_run_id"] == ingestion["id"]

    findings = _ok(client.get(reverse("v1:analysis-findings", args=[analysis["id"]])))["results"]
    by_rule = {(f["finding_type"], (f["concept"] or {}).get("normalized_name")) for f in findings}
    assert ("USE_BEFORE_EXPLANATION", "mole") in by_rule
    assert ("MISSING_EXPLANATION", "electronegativity") in by_rule
    assert ("BROKEN_SECTION_REFERENCE", None) in by_rule
    scores = [f["evidence_score"] for f in findings]
    assert scores == sorted(scores, reverse=True)

    # Evidence points at stored text; the client can resolve it through the sections API.
    broken = next(f for f in findings if f["finding_type"] == "BROKEN_SECTION_REFERENCE")
    item = broken["supporting_evidence"]["items"][0]
    block = TextBlock.objects.get(pk=item["text_block_id"])
    assert "Section 1.4" in block.normalized_text[item["start"] : item["end"]]

    mole = next(f for f in findings if f["finding_type"] == "USE_BEFORE_EXPLANATION")
    concept = _ok(
        client.get(
            reverse("v1:analysis-concept-detail", args=[analysis["id"], mole["concept"]["id"]])
        )
    )
    assert concept["concept"]["explanation_status"] in {"DEFINED", "EXPLAINED"}
    graph = _ok(
        client.get(
            reverse("v1:analysis-graph", args=[analysis["id"]]),
            {"concept": mole["concept"]["id"], "depth": "1"},
        )
    )
    assert graph["nodes"][0]["id"] == mole["concept"]["id"]
    section_scores = _ok(client.get(reverse("v1:analysis-sections", args=[analysis["id"]])))
    assert section_scores["count"] == sections["count"]

    reviewed = _ok(
        client.patch(
            reverse("v1:finding-detail", args=[mole["id"]]),
            {"review_status": "CONFIRMED", "review_note": "Move the definition earlier."},
            format="json",
        )
    )
    assert reviewed["reviewed_by"] == "editor"
    confirmed = _ok(
        client.get(
            reverse("v1:analysis-findings", args=[analysis["id"]]),
            {"review_status": "CONFIRMED"},
        )
    )
    assert [f["id"] for f in confirmed["results"]] == [mole["id"]]

    # Requesting the same analysis again is served from cache without new work.
    cached = _ok(client.post(analyses_url, {}, format="json"), 200)
    assert cached["id"] == analysis["id"]
    assert run_worker() == 0

    stored_name = Document.objects.get(pk=document_id).file.name
    with django_capture_on_commit_callbacks(execute=True):
        assert client.delete(reverse("v1:document-detail", args=[document_id])).status_code == 204
    assert not AnalysisRun.objects.exists()
    assert not Finding.objects.exists()
    assert stored_name is not None
    assert not get_document_storage().exists(stored_name)

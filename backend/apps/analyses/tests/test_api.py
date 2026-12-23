from typing import Any

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from apps.analyses.models import AnalysisRun, Concept, Finding, ReviewStatus, Severity
from apps.analyses.tests.factories import (
    ConceptFactory,
    DependencyFactory,
    FindingFactory,
    SucceededAnalysisRunFactory,
)
from apps.core.models import ProcessingStatus
from apps.documents.models import Document, Section
from apps.documents.tests.factories import SectionFactory

pytestmark = pytest.mark.django_db

RESULT_ENDPOINTS = (
    "v1:analysis-findings",
    "v1:analysis-concepts",
    "v1:analysis-sections",
    "v1:analysis-graph",
)


def _json(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.content
    return response.json()


# ---------------------------------------------------------------- requesting


def test_post_queues_then_returns_cached_result(
    api_client: APIClient, ingested_document: Document, django_capture_on_commit_callbacks: Any
) -> None:
    url = reverse("v1:document-analyses", args=[ingested_document.pk])

    with django_capture_on_commit_callbacks(execute=True):
        queued = _json(api_client.post(url, {}, format="json"), 202)
    assert queued["status"] == ProcessingStatus.QUEUED
    assert queued["document_id"] == str(ingested_document.pk)

    detail = _json(api_client.get(reverse("v1:analysis-detail", args=[queued["id"]])))
    assert detail["status"] == ProcessingStatus.SUCCEEDED
    assert detail["summary_statistics"]["concepts"] > 0

    cached = _json(api_client.post(url, {"force": False}, format="json"), 200)
    assert cached["id"] == queued["id"]

    history = _json(api_client.get(url))
    assert [item["id"] for item in history["results"]] == [queued["id"]]


def test_post_validates_configuration_strictly(
    api_client: APIClient, ingested_document: Document
) -> None:
    url = reverse("v1:document-analyses", args=[ingested_document.pk])

    error = _json(
        api_client.post(url, {"configuration": {"enabled_rules": ["NOPE"]}}, format="json"), 400
    )["error"]
    assert error["code"] == "invalid_configuration"
    assert "enabled_rules" in error["details"]

    malformed = _json(api_client.post(url, {"configuration": [1]}, format="json"), 400)
    assert malformed["error"]["code"] == "validation_error"
    assert not AnalysisRun.objects.exists()


def test_post_requires_a_successful_ingestion(api_client: APIClient, user: Any) -> None:
    from apps.documents.tests.factories import DocumentFactory  # noqa: PLC0415

    document = DocumentFactory(owner=user)

    error = _json(
        api_client.post(reverse("v1:document-analyses", args=[document.pk]), {}, format="json"),
        409,
    )["error"]
    assert error["code"] == "ingestion_not_ready"


def test_results_are_unavailable_until_the_analysis_succeeds(
    api_client: APIClient, user: Any
) -> None:
    run = SucceededAnalysisRunFactory(
        ingestion_run__document__owner=user, status=ProcessingStatus.QUEUED, progress=0
    )

    for name in RESULT_ENDPOINTS:
        error = _json(api_client.get(reverse(name, args=[run.pk])), 409)["error"]
        assert error["code"] == "analysis_not_ready"
    assert _json(api_client.get(reverse("v1:analysis-detail", args=[run.pk])))["progress"] == 0


# ---------------------------------------------------------------- scoping


def test_everything_is_scoped_to_the_document_owner(api_client: APIClient, other_user: Any) -> None:
    run = SucceededAnalysisRunFactory(ingestion_run__document__owner=other_user)
    concept = ConceptFactory(analysis_run=run)
    finding = FindingFactory(analysis_run=run)

    assert api_client.get(reverse("v1:analysis-detail", args=[run.pk])).status_code == 404
    for name in RESULT_ENDPOINTS:
        assert api_client.get(reverse(name, args=[run.pk])).status_code == 404
    concept_url = reverse("v1:analysis-concept-detail", args=[run.pk, concept.pk])
    assert api_client.get(concept_url).status_code == 404
    finding_url = reverse("v1:finding-detail", args=[finding.pk])
    assert api_client.get(finding_url).status_code == 404
    response = api_client.patch(finding_url, {"review_status": "CONFIRMED"}, format="json")
    assert response.status_code == 404
    document_url = reverse("v1:document-analyses", args=[run.document_id])
    assert api_client.get(document_url).status_code == 404
    assert api_client.post(document_url, {}, format="json").status_code == 404

    finding.refresh_from_db()
    assert finding.review_status == ReviewStatus.PENDING


def test_nested_ids_from_another_analysis_are_not_found(api_client: APIClient, user: Any) -> None:
    mine = SucceededAnalysisRunFactory(ingestion_run__document__owner=user)
    also_mine = SucceededAnalysisRunFactory(ingestion_run__document__owner=user)
    foreign_concept = ConceptFactory(analysis_run=also_mine)
    foreign_section = SectionFactory(ingestion_run=also_mine.ingestion_run)

    concept_url = reverse("v1:analysis-concept-detail", args=[mine.pk, foreign_concept.pk])
    assert api_client.get(concept_url).status_code == 404
    graph_url = reverse("v1:analysis-graph", args=[mine.pk])
    assert api_client.get(graph_url, {"concept": foreign_concept.pk}).status_code == 404
    assert api_client.get(graph_url, {"section": foreign_section.pk}).status_code == 404


def test_anonymous_requests_are_rejected(anonymous_client: APIClient) -> None:
    run = SucceededAnalysisRunFactory()

    response = anonymous_client.get(reverse("v1:analysis-detail", args=[run.pk]))

    assert response.status_code in (401, 403)


# ---------------------------------------------------------------- findings


def test_findings_filter_order_and_paginate(api_client: APIClient, user: Any) -> None:
    run = SucceededAnalysisRunFactory(ingestion_run__document__owner=user)
    section = SectionFactory(ingestion_run=run.ingestion_run)
    concept = ConceptFactory(analysis_run=run)
    high = FindingFactory(
        analysis_run=run, severity=Severity.HIGH, evidence_score=0.9, concept=concept
    )
    low = FindingFactory(
        analysis_run=run,
        severity=Severity.LOW,
        evidence_score=0.2,
        rule_identifier="BROKEN_SECTION_REFERENCE",
        primary_section=section,
    )
    medium = FindingFactory(analysis_run=run, severity=Severity.MEDIUM, evidence_score=0.6)
    url = reverse("v1:analysis-findings", args=[run.pk])

    def ids(**params: Any) -> list[str]:
        return [item["id"] for item in _json(api_client.get(url, params))["results"]]

    assert ids() == [str(high.pk), str(medium.pk), str(low.pk)]
    assert ids(ordering="evidence_score") == [str(low.pk), str(medium.pk), str(high.pk)]
    assert ids(ordering="-severity") == [str(high.pk), str(medium.pk), str(low.pk)]
    assert ids(severity="HIGH,LOW") == [str(high.pk), str(low.pk)]
    assert ids(finding_type="BROKEN_SECTION_REFERENCE") == [str(low.pk)]
    assert ids(concept=concept.pk) == [str(high.pk)]
    assert ids(section=section.pk) == [str(low.pk)]
    assert ids(min_evidence_score=0.5) == [str(high.pk), str(medium.pk)]
    assert ids(review_status="CONFIRMED") == []

    page = _json(api_client.get(url, {"page_size": 1}))
    assert page["count"] == 3
    assert len(page["results"]) == 1
    assert page["next"]

    for invalid in ({"severity": "SEVERE"}, {"min_evidence_score": 2}, {"ordering": "title"}):
        error = _json(api_client.get(url, invalid), 400)["error"]
        assert error["code"] == "validation_error"


def test_finding_list_query_count_is_constant(
    api_client: APIClient, user: Any, django_assert_max_num_queries: Any
) -> None:
    run = SucceededAnalysisRunFactory(ingestion_run__document__owner=user)
    section = SectionFactory(ingestion_run=run.ingestion_run)
    for _ in range(15):
        FindingFactory(
            analysis_run=run, concept=ConceptFactory(analysis_run=run), primary_section=section
        )

    with django_assert_max_num_queries(4):
        api_client.get(reverse("v1:analysis-findings", args=[run.pk]))


def test_finding_review_confirms_dismisses_and_resets(api_client: APIClient, user: Any) -> None:
    finding = FindingFactory(analysis_run__ingestion_run__document__owner=user)
    url = reverse("v1:finding-detail", args=[finding.pk])

    confirmed = _json(
        api_client.patch(url, {"review_status": "CONFIRMED", "review_note": " ok "}, format="json")
    )
    assert confirmed["review_status"] == "CONFIRMED"
    assert confirmed["review_note"] == "ok"
    assert confirmed["reviewed_by"] == user.username
    assert confirmed["reviewed_at"]

    dismissed = _json(api_client.patch(url, {"review_status": "DISMISSED"}, format="json"))
    assert dismissed["review_status"] == "DISMISSED"
    assert dismissed["review_note"] == "ok"

    reset = _json(api_client.patch(url, {"review_status": "PENDING"}, format="json"))
    assert reset["reviewed_by"] is None
    assert reset["reviewed_at"] is None
    assert reset["review_note"] == ""

    invalid = _json(api_client.patch(url, {"review_status": "MAYBE"}, format="json"), 400)
    assert invalid["error"]["code"] == "validation_error"


# ---------------------------------------------------------------- real analysis


def test_concepts_sections_and_detail_of_a_real_analysis(
    api_client: APIClient, analysis: AnalysisRun
) -> None:
    concepts = _json(
        api_client.get(reverse("v1:analysis-concepts", args=[analysis.pk]), {"search": "mole"})
    )["results"]
    mole = next(item for item in concepts if item["normalized_name"] == "mole")
    assert mole["uses_before_explanation"] >= 1
    assert mole["statistics"]["frequency_by_section"]

    detail = _json(
        api_client.get(
            reverse("v1:analysis-concept-detail", args=[analysis.pk, mole["id"]]),
            {"page_size": 2},
        )
    )
    assert detail["concept"]["id"] == mole["id"]
    assert detail["occurrences"]["count"] == mole["occurrence_count"]
    assert len(detail["occurrences"]["results"]) == 2
    occurrence = detail["occurrences"]["results"][0]
    assert "mole" in occurrence["excerpt"].lower()
    assert occurrence["section"]["heading"]
    assert any(item["occurrence_type"] == "DEFINITION" for item in detail["explanations"])
    assert any(f["finding_type"] == "USE_BEFORE_EXPLANATION" for f in detail["findings"])
    assert {"prerequisites", "dependents", "related"} <= detail.keys()

    sections = _json(api_client.get(reverse("v1:analysis-sections", args=[analysis.pk])))
    assert sections["count"] == Section.objects.filter(ingestion_run=analysis.ingestion_run).count()
    ranks = [item["rank"] for item in sections["results"]]
    assert ranks == sorted(ranks)
    total = sum(item["finding_count"] for item in sections["results"])
    assert (
        total
        == Finding.objects.filter(analysis_run=analysis, primary_section__isnull=False).count()
    )
    by_position = _json(
        api_client.get(
            reverse("v1:analysis-sections", args=[analysis.pk]), {"ordering": "position"}
        )
    )["results"]
    positions = [item["section"]["position"] for item in by_position]
    assert positions == sorted(positions)


def test_graph_of_a_real_analysis_is_consistent(
    api_client: APIClient, analysis: AnalysisRun
) -> None:
    url = reverse("v1:analysis-graph", args=[analysis.pk])

    graph = _json(api_client.get(url, {"depth": 2}))
    node_ids = {node["id"] for node in graph["nodes"]}
    assert node_ids
    assert all({edge["source"], edge["target"]} <= node_ids for edge in graph["edges"])
    assert graph["parameters"]["depth"] == 2

    mole = Concept.objects.get(analysis_run=analysis, normalized_name="mole")
    centered = _json(api_client.get(url, {"concept": str(mole.pk), "depth": "0"}))
    assert [node["id"] for node in centered["nodes"]] == [str(mole.pk)]
    assert centered["edges"] == []

    section = Section.objects.filter(ingestion_run=analysis.ingestion_run).first()
    assert section is not None
    assert _json(api_client.get(url, {"section": str(section.pk)}))["parameters"]["section"]


# ---------------------------------------------------------------- graph bounds


def test_graph_respects_node_limits_and_filters(api_client: APIClient, user: Any) -> None:
    run = SucceededAnalysisRunFactory(ingestion_run__document__owner=user)
    hub = ConceptFactory(analysis_run=run, significance_score=10.0)
    for index in range(12):
        leaf = ConceptFactory(analysis_run=run, significance_score=0.1)
        DependencyFactory(
            prerequisite_concept=hub,
            dependent_concept=leaf,
            evidence_score=0.9 if index < 3 else 0.2,
        )
    url = reverse("v1:analysis-graph", args=[run.pk])

    limited = _json(api_client.get(url, {"concept": hub.pk, "max_nodes": 5}))
    assert len(limited["nodes"]) == 5
    assert limited["truncated"] is True
    assert limited["nodes"][0]["id"] == str(hub.pk)
    assert limited["nodes"][0]["hops"] == 0

    strong = _json(api_client.get(url, {"concept": hub.pk, "min_evidence_score": 0.5}))
    assert len(strong["nodes"]) == 4
    assert len(strong["edges"]) == 3
    assert strong["truncated"] is False
    assert all(edge["directed"] for edge in strong["edges"])

    related_only = _json(api_client.get(url, {"concept": hub.pk, "relation_type": "RELATED"}))
    assert len(related_only["nodes"]) == 1

    for invalid in (
        {"depth": 4},
        {"max_nodes": 1000},
        {"relation_type": "CAUSES"},
        {"concept": hub.pk, "section": SectionFactory(ingestion_run=run.ingestion_run).pk},
    ):
        assert api_client.get(url, invalid).status_code == 400

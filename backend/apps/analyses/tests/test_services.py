from datetime import timedelta
from typing import Any
from unittest import mock

import pytest
from django.db import OperationalError
from django.utils import timezone

from apps.analyses import services
from apps.analyses.exceptions import InvalidAnalysisConfiguration
from apps.analyses.models import (
    AnalysisErrorCode,
    AnalysisRun,
    Concept,
    ConceptDependency,
    ConceptOccurrence,
    Finding,
    ReviewStatus,
    SectionScore,
)
from apps.analyses.tests.factories import AnalysisRunFactory, FindingFactory
from apps.core.exceptions import ResourceNotFound, ServiceUnavailable
from apps.core.models import ProcessingStatus
from apps.documents.exceptions import IngestionNotReady
from apps.documents.models import Document, IngestionRun, Section
from apps.documents.tests.factories import DocumentFactory, IngestionRunFactory
from engine.analysis.annotation import ModelNotInstalledError

pytestmark = pytest.mark.django_db


def _walk(value: Any) -> list[str]:
    """All mapping keys at any depth of a JSON-like value."""
    if isinstance(value, dict):
        return [key for k, v in value.items() for key in (k, *_walk(v))]
    if isinstance(value, list):
        return [key for item in value for key in _walk(item)]
    return []


@pytest.mark.usefixtures("immediate_constraints")
def test_analysis_publishes_consistent_results(analysis: AnalysisRun) -> None:
    assert analysis.attempt_count == 1
    assert analysis.progress == 100
    assert analysis.attempt_token is None
    findings = {
        (f.rule_identifier, f.concept.normalized_name if f.concept else None)
        for f in Finding.objects.filter(analysis_run=analysis).select_related("concept")
    }
    assert ("USE_BEFORE_EXPLANATION", "mole") in findings
    assert ("MISSING_EXPLANATION", "electronegativity") in findings
    assert ("BROKEN_SECTION_REFERENCE", None) in findings

    summary = analysis.summary_statistics
    assert summary["concepts"] == Concept.objects.filter(analysis_run=analysis).count()
    assert summary["findings"] == len(findings)
    assert summary["scoring_method"] == "agrawal2012"

    # Occurrence offsets point into the stored normalized text of the same ingestion run.
    for occurrence in ConceptOccurrence.objects.filter(analysis_run=analysis).select_related(
        "text_block", "concept"
    ):
        assert occurrence.text_block.ingestion_run_id == analysis.ingestion_run_id
        span = occurrence.text_block.normalized_text[
            occurrence.start_offset : occurrence.end_offset
        ]
        assert span.strip()
        assert span == span.strip()

    sections = Section.objects.filter(ingestion_run=analysis.ingestion_run).count()
    assert SectionScore.objects.filter(analysis_run=analysis).count() == sections
    assert ConceptDependency.objects.filter(analysis_run=analysis).exists()

    # Evidence references stored rows; engine-internal positions never leak.
    for finding in Finding.objects.filter(analysis_run=analysis):
        keys = _walk(finding.supporting_evidence)
        assert "block_position" not in keys
        assert "section_index" not in keys
        assert finding.supporting_evidence["items"]


def test_cached_result_is_returned_unless_forced(
    analysis: AnalysisRun, ingested_document: Document
) -> None:
    cached, created = services.request_analysis(document=ingested_document)
    assert (cached.pk, created) == (analysis.pk, False)

    forced, created = services.request_analysis(
        document=ingested_document, force=True, enqueue=False
    )
    assert created
    assert forced.pk != analysis.pk
    assert forced.status == ProcessingStatus.QUEUED


def test_configuration_changes_the_cache_key(
    analysis: AnalysisRun, ingested_document: Document
) -> None:
    other, created = services.request_analysis(
        document=ingested_document,
        configuration={"assumed_knowledge": ["mole"]},
        enqueue=False,
    )

    assert created
    assert other.configuration_fingerprint != analysis.configuration_fingerprint
    assert other.configuration["assumed_knowledge"] == ["mole"]


def test_active_run_is_reused_even_when_forced(ingested_document: Document) -> None:
    first, created = services.request_analysis(document=ingested_document, enqueue=False)
    assert created

    again, created = services.request_analysis(
        document=ingested_document, force=True, enqueue=False
    )

    assert (again.pk, created) == (first.pk, False)
    assert AnalysisRun.objects.count() == 1


@pytest.mark.parametrize(
    ("configuration", "field"),
    [
        ({"unknown": 1}, "unknown"),
        ({"minimum_concept_frequency": "two"}, "minimum_concept_frequency"),
        ({"enabled_rules": ["NOPE"]}, "enabled_rules"),
    ],
)
def test_invalid_configuration_is_rejected_with_details(
    ingested_document: Document, configuration: dict[str, Any], field: str
) -> None:
    with pytest.raises(InvalidAnalysisConfiguration) as excinfo:
        services.request_analysis(document=ingested_document, configuration=configuration)

    assert field in excinfo.value.details
    assert not AnalysisRun.objects.exists()


def test_ingestion_run_must_belong_to_the_document_and_have_succeeded(
    ingested_document: Document,
) -> None:
    foreign = IngestionRunFactory(status=ProcessingStatus.SUCCEEDED)
    with pytest.raises(ResourceNotFound):
        services.request_analysis(document=ingested_document, ingestion_run_id=foreign.pk)

    queued = IngestionRunFactory(document=ingested_document, status=ProcessingStatus.QUEUED)
    with pytest.raises(IngestionNotReady):
        services.request_analysis(document=ingested_document, ingestion_run_id=queued.pk)


def test_document_without_successful_ingestion_cannot_be_analyzed(user: Any) -> None:
    document = DocumentFactory(owner=user)
    IngestionRunFactory(document=document, status=ProcessingStatus.FAILED)

    with pytest.raises(IngestionNotReady):
        services.request_analysis(document=document)


def test_missing_nlp_model_is_reported_as_unavailable(ingested_document: Document) -> None:
    with (
        mock.patch.object(
            services, "model_version", side_effect=ModelNotInstalledError("not installed")
        ),
        pytest.raises(ServiceUnavailable) as excinfo,
    ):
        services.request_analysis(document=ingested_document)

    assert excinfo.value.code == "nlp_model_unavailable"


def test_version_mismatch_fails_without_publishing(ingested_document: Document) -> None:
    ingestion = IngestionRun.objects.get(document=ingested_document)
    run = AnalysisRunFactory(ingestion_run=ingestion, nlp_model_version="retired-model-0.1")

    services.run_analysis(run.pk)

    run.refresh_from_db()
    assert run.status == ProcessingStatus.FAILED
    assert run.error_code == AnalysisErrorCode.VERSION_MISMATCH
    assert not Concept.objects.filter(analysis_run=run).exists()


def test_duplicate_delivery_is_a_no_op(analysis: AnalysisRun) -> None:
    concepts = Concept.objects.filter(analysis_run=analysis).count()

    services.run_analysis(analysis.pk)

    analysis.refresh_from_db()
    assert analysis.status == ProcessingStatus.SUCCEEDED
    assert analysis.attempt_count == 1
    assert Concept.objects.filter(analysis_run=analysis).count() == concepts


def test_unknown_run_id_is_ignored() -> None:
    services.run_analysis(AnalysisRunFactory.build().pk)


def test_deleted_run_is_abandoned_without_publishing(ingested_document: Document) -> None:
    run, _ = services.request_analysis(document=ingested_document, enqueue=False)
    from engine.analysis.pipeline import analyze as real_analyze  # noqa: PLC0415

    def analyze_then_delete(*args: Any, **kwargs: Any) -> Any:
        result = real_analyze(*args, **kwargs)
        AnalysisRun.objects.filter(pk=run.pk).delete()
        return result

    with mock.patch("engine.analysis.pipeline.analyze", side_effect=analyze_then_delete):
        services.run_analysis(run.pk)

    assert not Concept.objects.exists()
    assert not Finding.objects.exists()


def test_transient_failures_retry_until_attempts_are_exhausted(
    ingested_document: Document, django_capture_on_commit_callbacks: Any, settings: Any
) -> None:
    settings.PROCESSING_MAX_ATTEMPTS = 2
    with (
        mock.patch(
            "engine.analysis.pipeline.analyze", side_effect=OperationalError("connection reset")
        ),
        django_capture_on_commit_callbacks(execute=True),
    ):
        run, _ = services.request_analysis(document=ingested_document)

    run.refresh_from_db()
    assert run.status == ProcessingStatus.FAILED
    assert run.error_code == AnalysisErrorCode.TRANSIENT
    assert run.attempt_count == 2


def test_unexpected_errors_fail_the_run_and_propagate(ingested_document: Document) -> None:
    run, _ = services.request_analysis(document=ingested_document, enqueue=False)

    with (
        mock.patch("engine.analysis.pipeline.analyze", side_effect=ZeroDivisionError),
        pytest.raises(ZeroDivisionError),
    ):
        services.run_analysis(run.pk)

    run.refresh_from_db()
    assert run.status == ProcessingStatus.FAILED
    assert run.error_code == AnalysisErrorCode.INTERNAL


def test_recover_requeues_stale_analyses(settings: Any) -> None:
    settings.PROCESSING_STALE_AFTER_SECONDS = 60
    stale = AnalysisRunFactory(
        status=ProcessingStatus.RUNNING,
        attempt_count=1,
        attempt_token="00000000-0000-0000-0000-000000000001",
        heartbeat_at=timezone.now() - timedelta(minutes=5),
    )

    with mock.patch.object(services, "_enqueue_analysis") as enqueue:
        report = services.recover_analyses()

    stale.refresh_from_db()
    assert report.requeued == 1
    assert stale.status == ProcessingStatus.QUEUED
    assert stale.error_code == AnalysisErrorCode.INTERRUPTED
    enqueue.assert_called_once()


def test_review_confirms_and_resets_findings(user: Any) -> None:
    finding = FindingFactory()

    services.review_finding(
        finding=finding, reviewer=user, review_status=ReviewStatus.CONFIRMED, note="Agreed."
    )
    finding.refresh_from_db()
    assert finding.review_status == ReviewStatus.CONFIRMED
    assert finding.reviewed_by_id == user.pk
    assert finding.reviewed_at is not None
    assert finding.review_note == "Agreed."

    services.review_finding(finding=finding, reviewer=user, review_status=ReviewStatus.PENDING)
    finding.refresh_from_db()
    assert finding.review_status == ReviewStatus.PENDING
    assert finding.reviewed_by is None
    assert finding.reviewed_at is None
    assert finding.review_note == ""

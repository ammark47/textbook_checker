"""Races between real PostgreSQL connections (one per thread, committed transactions)."""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any
from unittest import mock

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.utils import timezone

from apps.analyses import services as analysis_services
from apps.analyses.models import AnalysisRun, Concept
from apps.core import processing
from apps.core.models import ProcessingStatus
from apps.documents import services as document_services
from apps.documents.models import Document

pytestmark = [pytest.mark.integration, pytest.mark.django_db(transaction=True)]

THREADS = 6


def _race[T](action: Callable[[], T], threads: int = THREADS) -> list[T]:
    """Start ``action`` in several threads at the same instant and collect the results."""
    barrier = threading.Barrier(threads)

    def contender() -> T:
        try:
            barrier.wait(timeout=10)
            return action()
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=threads) as pool:
        return [future.result() for future in [pool.submit(contender) for _ in range(threads)]]


@pytest.fixture
def ingested_document(user: User, chemistry_docx: bytes) -> Document:
    document, run = document_services.upload_document(
        owner=user,
        uploaded_file=SimpleUploadedFile("chemistry.docx", chemistry_docx),
        enqueue=False,
    )
    document_services.run_ingestion(run.pk)
    return document


def test_concurrent_identical_requests_create_one_run(ingested_document: Document) -> None:
    results = _race(
        lambda: analysis_services.request_analysis(document=ingested_document, enqueue=False)
    )

    assert len({run.pk for run, _ in results}) == 1
    assert sum(created for _, created in results) == 1
    assert AnalysisRun.objects.count() == 1


def test_concurrent_deliveries_claim_a_run_once(ingested_document: Document) -> None:
    run, _ = analysis_services.request_analysis(document=ingested_document, enqueue=False)

    leases = _race(lambda: processing.claim(AnalysisRun, run.pk))

    assert sum(lease is not None for lease in leases) == 1
    run.refresh_from_db()
    assert run.attempt_count == 1


def test_concurrent_task_executions_publish_once(ingested_document: Document) -> None:
    run, _ = analysis_services.request_analysis(document=ingested_document, enqueue=False)

    _race(lambda: analysis_services.run_analysis(run.pk), threads=3)

    run.refresh_from_db()
    assert run.status == ProcessingStatus.SUCCEEDED
    assert run.attempt_count == 1
    assert Concept.objects.filter(analysis_run=run).count() == run.summary_statistics["concepts"]


def test_superseded_worker_cannot_publish(ingested_document: Document, settings: Any) -> None:
    """A worker that lost its lease (stale heartbeat, run re-queued and re-claimed by another
    worker) must not publish, even though it finished its computation."""
    settings.PROCESSING_STALE_AFTER_SECONDS = 60
    run, _ = analysis_services.request_analysis(document=ingested_document, enqueue=False)
    from engine.analysis.pipeline import analyze  # noqa: PLC0415

    def stall_then_lose_lease(*args: Any, **kwargs: Any) -> Any:
        result = analyze(*args, **kwargs)
        AnalysisRun.objects.filter(pk=run.pk).update(
            heartbeat_at=timezone.now() - timedelta(hours=1)
        )
        with mock.patch.object(analysis_services, "_enqueue_analysis"):
            assert analysis_services.recover_analyses().requeued == 1
        assert processing.claim(AnalysisRun, run.pk) is not None
        return result

    with mock.patch("engine.analysis.pipeline.analyze", side_effect=stall_then_lose_lease):
        analysis_services.run_analysis(run.pk)

    run.refresh_from_db()
    assert run.status == ProcessingStatus.RUNNING
    assert run.attempt_count == 2
    assert not Concept.objects.filter(analysis_run=run).exists()

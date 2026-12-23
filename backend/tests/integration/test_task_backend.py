"""Ingestion and analysis through the production ``DatabaseBackend`` and worker task runner."""

from datetime import timedelta
from typing import Any
from unittest import mock

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.db import OperationalError, transaction
from django.tasks import TaskResultStatus
from django.utils import timezone
from django_tasks_db.models import DBTaskResult

from apps.analyses import services as analysis_services
from apps.analyses.models import AnalysisRun, Concept, Finding
from apps.analyses.tasks import analyze_document_task
from apps.core.models import ProcessingStatus
from apps.documents import services as document_services
from apps.documents.models import Document, IngestionRun
from tests.conftest import RunWorker

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


def _upload(user: User, content: bytes) -> tuple[Document, IngestionRun]:
    return document_services.upload_document(
        owner=user, uploaded_file=SimpleUploadedFile("chemistry.docx", content)
    )


@pytest.mark.usefixtures("database_tasks")
def test_dispatch_is_atomic_with_application_rows(user: User, chemistry_docx: bytes) -> None:
    class Abort(Exception):
        pass

    enqueued: list[int] = []

    def upload_then_roll_back() -> None:
        with transaction.atomic():
            _upload(user, chemistry_docx)
            enqueued.append(DBTaskResult.objects.count())
            raise Abort

    with pytest.raises(Abort):
        upload_then_roll_back()

    assert enqueued == [1]
    assert not IngestionRun.objects.exists()
    assert not DBTaskResult.objects.exists()


def test_worker_runs_ingestion_then_analysis(
    user: User, chemistry_docx: bytes, run_worker: RunWorker
) -> None:
    document, ingestion = _upload(user, chemistry_docx)
    task = DBTaskResult.objects.get()
    assert task.status == TaskResultStatus.READY
    assert task.args_kwargs["kwargs"] == {"ingestion_run_id": str(ingestion.pk)}

    assert run_worker() == 1
    ingestion.refresh_from_db()
    assert ingestion.status == ProcessingStatus.SUCCEEDED

    analysis, created = analysis_services.request_analysis(document=document)
    assert created
    assert run_worker() == 1
    analysis.refresh_from_db()
    assert analysis.status == ProcessingStatus.SUCCEEDED, analysis.error_message
    assert Finding.objects.filter(analysis_run=analysis).exists()
    assert set(DBTaskResult.objects.values_list("status", flat=True)) == {
        TaskResultStatus.SUCCESSFUL
    }


def test_transient_failure_is_retried_through_a_new_task(
    user: User, chemistry_docx: bytes, run_worker: RunWorker
) -> None:
    document, _ = _upload(user, chemistry_docx)
    run_worker()
    from engine.analysis.pipeline import analyze  # noqa: PLC0415

    calls = {"count": 0}

    def flaky(*args: Any, **kwargs: Any) -> Any:
        calls["count"] += 1
        if calls["count"] == 1:
            raise OperationalError("server closed the connection unexpectedly")
        return analyze(*args, **kwargs)

    analysis, _ = analysis_services.request_analysis(document=document)
    with mock.patch("engine.analysis.pipeline.analyze", side_effect=flaky):
        assert run_worker() == 2

    analysis.refresh_from_db()
    assert analysis.status == ProcessingStatus.SUCCEEDED
    assert analysis.attempt_count == 2
    assert (
        DBTaskResult.objects.filter(
            args_kwargs__kwargs={"analysis_run_id": str(analysis.pk)}
        ).count()
        == 2
    )


def test_duplicate_task_delivery_publishes_once(
    user: User, chemistry_docx: bytes, run_worker: RunWorker
) -> None:
    document, _ = _upload(user, chemistry_docx)
    run_worker()
    analysis, _ = analysis_services.request_analysis(document=document)
    analyze_document_task.enqueue(analysis_run_id=str(analysis.pk))

    assert run_worker() == 2

    analysis.refresh_from_db()
    assert analysis.status == ProcessingStatus.SUCCEEDED
    assert analysis.attempt_count == 1
    concepts = Concept.objects.filter(analysis_run=analysis)
    assert concepts.count() == analysis.summary_statistics["concepts"]


def test_recovery_redispatches_a_lost_task(
    user: User, chemistry_docx: bytes, run_worker: RunWorker, settings: Any
) -> None:
    settings.PROCESSING_REDISPATCH_AFTER_SECONDS = 0
    _, ingestion = _upload(user, chemistry_docx)
    DBTaskResult.objects.all().delete()

    report = document_services.recover_ingestions()

    assert report.redispatched == 1
    assert run_worker() == 1
    ingestion.refresh_from_db()
    assert ingestion.status == ProcessingStatus.SUCCEEDED


def test_worker_healthcheck_detects_a_stalled_queue(
    user: User, chemistry_docx: bytes, run_worker: RunWorker
) -> None:
    call_command("worker_healthcheck")
    _upload(user, chemistry_docx)
    call_command("worker_healthcheck", "--max-wait-seconds", "60")

    DBTaskResult.objects.update(enqueued_at=timezone.now() - timedelta(minutes=5))
    with pytest.raises(CommandError, match="waited"):
        call_command("worker_healthcheck", "--max-wait-seconds", "60")

    run_worker()
    call_command("worker_healthcheck", "--max-wait-seconds", "60")


def test_failed_task_marks_the_run_failed(
    user: User, chemistry_docx: bytes, run_worker: RunWorker
) -> None:
    document, _ = _upload(user, chemistry_docx)
    run_worker()
    analysis, _ = analysis_services.request_analysis(document=document)

    with mock.patch("engine.analysis.pipeline.analyze", side_effect=RuntimeError("bug")):
        run_worker()

    analysis.refresh_from_db()
    assert analysis.status == ProcessingStatus.FAILED
    assert analysis.error_code == "INTERNAL"
    assert "RuntimeError" in analysis.error_message
    task = DBTaskResult.objects.get(args_kwargs__kwargs={"analysis_run_id": str(analysis.pk)})
    assert task.status == TaskResultStatus.FAILED
    assert not AnalysisRun.objects.filter(status__in=["QUEUED", "RUNNING"]).exists()

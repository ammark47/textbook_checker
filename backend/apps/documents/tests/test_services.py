from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import timedelta
from typing import Any
from unittest import mock

import pytest
from django.contrib.auth.models import User
from django.core.files import File
from django.db import OperationalError
from django.utils import timezone

from apps.core.models import ProcessingStatus
from apps.documents import services
from apps.documents.exceptions import DocumentRejected
from apps.documents.models import (
    BlockType,
    Document,
    IngestionErrorCode,
    IngestionRun,
    Section,
    SectionKind,
    TextBlock,
    get_document_storage,
)
from apps.documents.tests.conftest import UploadFactory
from apps.documents.tests.factories import DocumentFactory, IngestionRunFactory
from engine.ingestion import PARSER_VERSION
from engine.tests.fixtures.builders import (
    build_encrypted_pdf,
    build_image_only_pdf,
)

pytestmark = pytest.mark.django_db

type Capture = Callable[..., AbstractContextManager[Any]]


def _upload_and_run(user: User, upload: File[bytes], capture: Capture) -> IngestionRun:
    with capture(execute=True):
        _, run = services.upload_document(owner=user, uploaded_file=upload)
    run.refresh_from_db()
    return run


def test_upload_stores_file_and_ingests_structure(
    user, make_upload: UploadFactory, django_capture_on_commit_callbacks: Capture
) -> None:
    run = _upload_and_run(user, make_upload(), django_capture_on_commit_callbacks)

    assert run.status == ProcessingStatus.SUCCEEDED, run.error_message
    assert run.parser_version == PARSER_VERSION
    assert run.attempt_count == 1
    assert run.progress == 100
    assert run.page_count
    assert run.page_count >= 1
    assert run.word_count
    assert run.word_count > 100
    document = run.document
    assert document.title == "textbook"
    assert document.detected_language == "en"
    assert document.file.name is not None
    assert get_document_storage().exists(document.file.name)
    assert document.file.name.endswith("/original.pdf")

    sections = list(Section.objects.filter(ingestion_run=run).order_by("position"))
    assert run.section_count == len(sections)
    headings = [section.heading for section in sections]
    assert "Chapter 1 Vectors" in headings
    glossary = next(section for section in sections if section.heading == "Glossary")
    assert glossary.kind == SectionKind.GLOSSARY
    child = next(section for section in sections if section.heading == "1.1 Vector addition")
    assert child.parent is not None
    assert child.parent.heading == "Chapter 1 Vectors"

    block = TextBlock.objects.filter(ingestion_run=run, block_type=BlockType.PARAGRAPH).first()
    assert block is not None
    assert block.source_metadata["offset_map"]
    assert block.source_metadata["locator"]["page"] == block.page_number


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (b"plain text is not a textbook", "unsupported_format"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100, "encrypted"),
        (b"PK\x03\x04 not really a zip", "malformed"),
    ],
)
def test_upload_rejects_invalid_content_without_storing(
    user, make_upload: UploadFactory, content: bytes, code: str
) -> None:
    with pytest.raises(DocumentRejected) as excinfo:
        services.upload_document(owner=user, uploaded_file=make_upload(content, "book.pdf"))

    assert excinfo.value.code == code
    assert not Document.objects.exists()


def test_upload_rejects_oversized_file(user, make_upload: UploadFactory, settings) -> None:
    settings.DOCUMENT_MAX_UPLOAD_BYTES = 100

    with pytest.raises(DocumentRejected) as excinfo:
        services.upload_document(owner=user, uploaded_file=make_upload())

    assert excinfo.value.code == "file_too_large"


def test_failed_database_write_removes_stored_file(user, make_upload: UploadFactory) -> None:
    storage = get_document_storage()
    with (
        mock.patch.object(services, "_create_ingestion_run", side_effect=RuntimeError("boom")),
        mock.patch.object(storage, "delete", wraps=storage.delete) as delete,
        pytest.raises(RuntimeError),
    ):
        services.upload_document(owner=user, uploaded_file=make_upload())

    delete.assert_called_once()
    assert not storage.exists(delete.call_args.args[0])
    assert not Document.objects.exists()


@pytest.mark.parametrize(
    ("build", "code"),
    [
        (build_encrypted_pdf, IngestionErrorCode.ENCRYPTED),
        (lambda pdf: build_image_only_pdf(), IngestionErrorCode.OCR_REQUIRED),
    ],
)
def test_unprocessable_documents_fail_with_specific_code(
    user,
    make_upload: UploadFactory,
    textbook_pdf: bytes,
    django_capture_on_commit_callbacks: Capture,
    build: Callable[[bytes], bytes],
    code: str,
) -> None:
    run = _upload_and_run(
        user, make_upload(build(textbook_pdf)), django_capture_on_commit_callbacks
    )

    assert run.status == ProcessingStatus.FAILED
    assert run.error_code == code
    assert run.attempt_count == 1
    assert run.attempt_token is None
    assert not Section.objects.filter(ingestion_run=run).exists()


def test_checksum_mismatch_fails_ingestion(user) -> None:
    run = IngestionRunFactory(document__owner=user, document__checksum="0" * 64)

    services.run_ingestion(run.pk)

    run.refresh_from_db()
    assert run.status == ProcessingStatus.FAILED
    assert run.error_code == IngestionErrorCode.CHECKSUM_MISMATCH


def test_missing_stored_file_fails_ingestion(user) -> None:
    run = IngestionRunFactory(document__owner=user)
    get_document_storage().delete(run.document.file.name)

    services.run_ingestion(run.pk)

    run.refresh_from_db()
    assert run.status == ProcessingStatus.FAILED
    assert run.error_code == IngestionErrorCode.FILE_MISSING


def test_duplicate_delivery_is_a_no_op(
    user, make_upload: UploadFactory, django_capture_on_commit_callbacks: Capture
) -> None:
    run = _upload_and_run(user, make_upload(), django_capture_on_commit_callbacks)
    sections_before = Section.objects.filter(ingestion_run=run).count()

    services.run_ingestion(run.pk)

    run.refresh_from_db()
    assert run.status == ProcessingStatus.SUCCEEDED
    assert run.attempt_count == 1
    assert Section.objects.filter(ingestion_run=run).count() == sections_before


def test_transient_failures_retry_until_attempts_are_exhausted(
    user, make_upload: UploadFactory, django_capture_on_commit_callbacks: Capture, settings
) -> None:
    settings.PROCESSING_MAX_ATTEMPTS = 3
    with mock.patch(
        "apps.documents.services.ingest", side_effect=OperationalError("connection reset")
    ):
        run = _upload_and_run(user, make_upload(), django_capture_on_commit_callbacks)

    assert run.status == ProcessingStatus.FAILED
    assert run.error_code == IngestionErrorCode.TRANSIENT
    assert run.attempt_count == 3


def test_deleted_run_is_abandoned_without_publishing(user, make_upload: UploadFactory) -> None:
    _, run = services.upload_document(owner=user, uploaded_file=make_upload(), enqueue=False)
    real_ingest = services.ingest  # type: ignore[attr-defined]

    def ingest_then_delete(*args: Any, **kwargs: Any) -> Any:
        result = real_ingest(*args, **kwargs)
        IngestionRun.objects.filter(pk=run.pk).delete()
        return result

    with mock.patch("apps.documents.services.ingest", side_effect=ingest_then_delete):
        services.run_ingestion(run.pk)

    assert not Section.objects.exists()
    assert not TextBlock.objects.exists()


def test_unexpected_errors_fail_the_run_and_propagate(user, make_upload: UploadFactory) -> None:
    _, run = services.upload_document(owner=user, uploaded_file=make_upload(), enqueue=False)

    with (
        mock.patch("apps.documents.services.ingest", side_effect=ZeroDivisionError),
        pytest.raises(ZeroDivisionError),
    ):
        services.run_ingestion(run.pk)

    run.refresh_from_db()
    assert run.status == ProcessingStatus.FAILED
    assert run.error_code == IngestionErrorCode.INTERNAL


def test_request_ingestion_reuses_active_run_and_creates_new_runs(
    user, make_upload: UploadFactory, django_capture_on_commit_callbacks: Capture
) -> None:
    document, first = services.upload_document(
        owner=user, uploaded_file=make_upload(), enqueue=False
    )

    same, created = services.request_ingestion(document=document)
    assert (same.pk, created) == (first.pk, False)

    with django_capture_on_commit_callbacks(execute=True):
        services.run_ingestion(first.pk)
        second, created = services.request_ingestion(document=document)

    assert created
    assert second.pk != first.pk
    second.refresh_from_db()
    assert second.status == ProcessingStatus.SUCCEEDED
    # Earlier successful results are preserved; each run owns its own structure.
    assert Section.objects.filter(ingestion_run=first).exists()
    assert Section.objects.filter(ingestion_run=second).exists()


def test_delete_document_cascades_and_removes_file_after_commit(
    user, make_upload: UploadFactory, django_capture_on_commit_callbacks: Capture
) -> None:
    run = _upload_and_run(user, make_upload(), django_capture_on_commit_callbacks)
    document = run.document
    name = document.file.name
    assert name is not None

    with django_capture_on_commit_callbacks(execute=True):
        services.delete_document(document=document)

    assert not Document.objects.exists()
    assert not IngestionRun.objects.exists()
    assert not TextBlock.objects.exists()
    assert not get_document_storage().exists(name)


def test_recover_requeues_stale_runs(user, settings) -> None:
    settings.PROCESSING_STALE_AFTER_SECONDS = 60
    document = DocumentFactory(owner=user)
    stale = IngestionRunFactory(
        document=document,
        status=ProcessingStatus.RUNNING,
        attempt_count=1,
        attempt_token="00000000-0000-0000-0000-000000000001",
        heartbeat_at=timezone.now() - timedelta(minutes=5),
    )

    with mock.patch.object(services, "_enqueue_ingestion") as enqueue:
        report = services.recover_ingestions()

    stale.refresh_from_db()
    assert report.requeued == 1
    assert stale.status == ProcessingStatus.QUEUED
    assert stale.error_code == IngestionErrorCode.INTERRUPTED
    enqueue.assert_called_once()

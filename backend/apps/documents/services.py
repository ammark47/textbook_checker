"""Document upload, ingestion, and deletion use cases."""

import dataclasses
import logging
import uuid
from datetime import timedelta
from pathlib import PurePath
from typing import Any

from django.conf import settings
from django.contrib.auth.models import User
from django.core.files import File
from django.db import IntegrityError, InterfaceError, OperationalError, transaction
from django.utils import timezone

from apps.core import processing
from apps.core.dispatch import dispatch
from apps.core.models import ACTIVE_STATUSES
from apps.documents import tasks
from apps.documents.exceptions import DocumentRejected, StoredFileIntegrityError
from apps.documents.models import (
    Document,
    DocumentFormat,
    IngestionErrorCode,
    IngestionRun,
    Section,
    TextBlock,
    document_upload_path,
    get_document_storage,
)
from apps.documents.storage import delete_stored_file, open_verified_copy, sha256_of
from engine.ingestion import PARSER_VERSION
from engine.ingestion.configuration import IngestionConfiguration
from engine.ingestion.errors import IngestionError, UnsupportedFormatError
from engine.ingestion.formats import check_archive_limits, detect_format
from engine.ingestion.pipeline import ingest
from engine.ingestion.schemas import DocumentFormat as EngineFormat
from engine.ingestion.schemas import IngestedDocument

logger = logging.getLogger(__name__)

_CONTENT_TYPES = {EngineFormat.PDF: DocumentFormat.PDF, EngineFormat.DOCX: DocumentFormat.DOCX}
_EXTENSIONS = {EngineFormat.PDF: ".pdf", EngineFormat.DOCX: ".docx"}
_TRANSIENT_ERRORS = (OperationalError, InterfaceError)


def ingestion_configuration() -> IngestionConfiguration:
    return IngestionConfiguration(
        max_pages=settings.DOCUMENT_MAX_PAGES,
        max_uncompressed_bytes=settings.DOCX_MAX_UNCOMPRESSED_BYTES,
        max_compression_ratio=settings.DOCX_MAX_COMPRESSION_RATIO,
        max_archive_entries=settings.DOCX_MAX_ARCHIVE_ENTRIES,
    )


def _configuration_from_run(run: IngestionRun) -> IngestionConfiguration:
    known = {field.name for field in dataclasses.fields(IngestionConfiguration)}
    return IngestionConfiguration(**{k: v for k, v in run.configuration.items() if k in known})


def _enqueue_ingestion(run: IngestionRun, delay: timedelta | None = None) -> None:
    run_after = timezone.now() + delay if delay else None
    dispatch(tasks.ingest_document_task, run_after=run_after, ingestion_run_id=str(run.pk))


# ---------------------------------------------------------------- upload


def _validate_upload(uploaded_file: File[bytes]) -> EngineFormat:
    size = uploaded_file.size or 0
    if size == 0:
        raise DocumentRejected("The uploaded file is empty.", code="empty_file")
    if size > settings.DOCUMENT_MAX_UPLOAD_BYTES:
        raise DocumentRejected(
            f"The file exceeds the maximum upload size of {settings.DOCUMENT_MAX_UPLOAD_BYTES} "
            "bytes.",
            code="file_too_large",
        )
    uploaded_file.seek(0)
    stream: Any = uploaded_file.file
    try:
        document_format = detect_format(stream)
        if document_format == EngineFormat.DOCX:
            check_archive_limits(stream, ingestion_configuration())
    except UnsupportedFormatError as exc:
        raise DocumentRejected(str(exc), code="unsupported_format") from exc
    except IngestionError as exc:
        raise DocumentRejected(str(exc), code=exc.code.lower()) from exc
    return document_format


def upload_document(
    *,
    owner: User,
    uploaded_file: File[bytes],
    title: str | None = None,
    enqueue: bool = True,
) -> tuple[Document, IngestionRun]:
    """Validate and store an uploaded textbook and queue its first ingestion.

    The file is written before the database transaction (storage writes cannot be rolled
    back); if the transaction fails the file is deleted again, and any remaining orphan is
    removed by ``cleanup_orphaned_files``.
    """
    document_format = _validate_upload(uploaded_file)
    original_filename = PurePath(uploaded_file.name or "document").name[:255]
    checksum = sha256_of(uploaded_file)
    document = Document(
        id=uuid.uuid7(),
        owner=owner,
        title=(title or PurePath(original_filename).stem or "Untitled")[:255],
        original_filename=original_filename,
        content_type=_CONTENT_TYPES[document_format],
        file_size=uploaded_file.size or 0,
        checksum=checksum,
    )
    storage = get_document_storage()
    target = document_upload_path(document, f"original{_EXTENSIONS[document_format]}")
    stored_name = storage.save(target, uploaded_file)
    document.file.name = stored_name
    try:
        with transaction.atomic():
            document.save(force_insert=True)
            run = _create_ingestion_run(document, enqueue=enqueue)
    except Exception:
        delete_stored_file(stored_name, storage)
        raise
    logger.info(
        "Document uploaded.",
        extra={
            "document_id": str(document.pk),
            "ingestion_run_id": str(run.pk),
            "bytes": document.file_size,
        },
    )
    return document, run


def _create_ingestion_run(document: Document, *, enqueue: bool) -> IngestionRun:
    run = IngestionRun.objects.create(
        document=document,
        parser_version=PARSER_VERSION,
        configuration=ingestion_configuration().to_dict(),
    )
    if enqueue:
        _enqueue_ingestion(run)
    return run


def request_ingestion(*, document: Document) -> tuple[IngestionRun, bool]:
    """Queue a re-ingestion of an existing document with the current parser.

    Returns ``(run, created)``. An already active run for the current parser version is
    returned instead of creating a duplicate. Earlier successful runs are left untouched.
    """
    active = IngestionRun.objects.filter(
        document=document, parser_version=PARSER_VERSION, status__in=ACTIVE_STATUSES
    ).first()
    if active is not None:
        return active, False
    try:
        with transaction.atomic():
            return _create_ingestion_run(document, enqueue=True), True
    except IntegrityError:
        # A concurrent request created the active run first (partial unique constraint).
        existing = IngestionRun.objects.get(
            document=document, parser_version=PARSER_VERSION, status__in=ACTIVE_STATUSES
        )
        return existing, False


# ---------------------------------------------------------------- deletion


def delete_document(*, document: Document) -> None:
    """Delete a document, all derived data, and (after commit) its stored file.

    Safe during active processing: workers detect the missing run (``LeaseLost``) at their
    next heartbeat or when publishing, and publishing holds a row lock that this deletion
    waits for, so partial results can never be left behind.
    """
    with transaction.atomic():
        locked = Document.objects.select_for_update().get(pk=document.pk)
        stored_name = locked.file.name
        locked.delete()
        if stored_name:
            transaction.on_commit(lambda: delete_stored_file(stored_name))
    logger.info("Document deleted.", extra={"document_id": str(document.pk)})


# ---------------------------------------------------------------- ingestion execution


def run_ingestion(ingestion_run_id: uuid.UUID) -> None:
    """Execute an ingestion run. Idempotent: duplicate or late deliveries are no-ops."""
    lease = processing.claim(IngestionRun, ingestion_run_id)
    if lease is None:
        logger.info(
            "Ingestion run not claimable (already processed, running, or deleted).",
            extra={"ingestion_run_id": str(ingestion_run_id)},
        )
        return
    log_context = {"ingestion_run_id": str(ingestion_run_id), "attempt": lease.attempt}
    logger.info("Ingestion started.", extra=log_context)

    def report(stage: str, percent: int) -> None:
        # Extraction maps to 10-80%; structuring and persistence use the remainder.
        scaled = {"extracting": 10 + int(percent * 0.7), "structuring": 82}.get(stage, percent)
        processing.heartbeat(IngestionRun, lease, stage=stage, progress=scaled)

    try:
        run = IngestionRun.objects.select_related("document").get(pk=ingestion_run_id)
        processing.heartbeat(IngestionRun, lease, stage="reading", progress=5)
        with open_verified_copy(run.document) as stream:
            ingested = ingest(stream, _configuration_from_run(run), progress=report)
        processing.heartbeat(IngestionRun, lease, stage="persisting", progress=90)
        _publish(lease, run.document_id, ingested)
    except processing.LeaseLost:
        logger.info("Ingestion abandoned: run deleted or reclaimed.", extra=log_context)
    except IngestionRun.DoesNotExist:
        logger.info("Ingestion abandoned: run deleted.", extra=log_context)
    except IngestionError as exc:
        processing.fail(IngestionRun, lease, code=exc.code, message=str(exc))
        logger.info("Ingestion rejected document.", extra={**log_context, "error_code": exc.code})
    except StoredFileIntegrityError as exc:
        processing.fail(IngestionRun, lease, code=exc.code, message=str(exc))
        logger.error("Stored document failed checksum verification.", extra=log_context)
    except FileNotFoundError:
        processing.fail(
            IngestionRun,
            lease,
            code=IngestionErrorCode.FILE_MISSING,
            message="The stored document file is missing.",
        )
        logger.error("Stored document file is missing.", extra=log_context)
    except _TRANSIENT_ERRORS as exc:
        retried = processing.schedule_retry(
            IngestionRun,
            lease,
            code=IngestionErrorCode.TRANSIENT,
            message=f"{type(exc).__name__}: {exc}",
            redispatch=_enqueue_ingestion,
        )
        logger.warning("Transient ingestion failure.", extra={**log_context, "retried": retried})
    except Exception as exc:
        processing.fail(
            IngestionRun,
            lease,
            code=IngestionErrorCode.INTERNAL,
            message=f"Unexpected error: {type(exc).__name__}",
        )
        logger.exception("Ingestion failed unexpectedly.", extra=log_context)
        raise
    else:
        logger.info(
            "Ingestion succeeded.",
            extra={**log_context, "pages": ingested.page_count, "words": ingested.word_count},
        )


def _publish(lease: processing.Lease, document_id: uuid.UUID, ingested: IngestedDocument) -> None:
    """Persist the ingestion result atomically, only if this worker still owns the run."""
    batch_size = settings.PERSISTENCE_BATCH_SIZE
    with transaction.atomic():
        run = processing.lock_for_publish(IngestionRun, lease)
        section_ids = [uuid.uuid7() for _ in ingested.sections]
        Section.objects.bulk_create(
            (
                Section(
                    id=section_ids[node.index],
                    ingestion_run_id=run.pk,
                    parent_id=section_ids[node.parent_index]
                    if node.parent_index is not None
                    else None,
                    heading=node.heading,
                    section_number=node.number,
                    kind=node.kind.value,
                    depth=node.depth,
                    position=node.index,
                    start_page=node.start_page,
                    end_page=node.end_page,
                    word_count=node.word_count,
                )
                for node in ingested.sections
            ),
            batch_size=batch_size,
        )
        TextBlock.objects.bulk_create(
            (
                TextBlock(
                    ingestion_run_id=run.pk,
                    section_id=section_ids[block.section_index],
                    block_type=block.kind.value,
                    original_text=block.original_text,
                    normalized_text=block.normalized_text,
                    page_number=block.page_number,
                    position=block.position,
                    source_metadata={
                        "offset_map": [list(segment) for segment in block.offset_map],
                        "locator": dict(block.locator),
                        "style": dict(block.style),
                    },
                )
                for block in ingested.blocks
            ),
            batch_size=batch_size,
        )
        run.page_count = ingested.page_count
        run.section_count = len(ingested.sections)
        run.word_count = ingested.word_count
        run.extraction_warnings = [warning.to_dict() for warning in ingested.warnings]
        run.extraction_statistics = dict(ingested.statistics)
        processing.mark_succeeded(
            run,
            extra_fields=[
                "page_count",
                "section_count",
                "word_count",
                "extraction_warnings",
                "extraction_statistics",
            ],
        )
        Document.objects.filter(pk=document_id).update(detected_language=ingested.language)


def recover_ingestions() -> processing.RecoveryReport:
    return processing.recover(IngestionRun, redispatch=_enqueue_ingestion)

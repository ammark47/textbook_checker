"""Owner-scoped reads. Every lookup goes through the authenticated user so nested identifiers
can never reach another user's data."""

from uuid import UUID

from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
from django.db.models import Prefetch, QuerySet

from apps.core.exceptions import ResourceNotFound
from apps.core.models import ProcessingStatus
from apps.documents.exceptions import IngestionNotReady
from apps.documents.models import Document, IngestionRun, Section, TextBlock

User = AbstractBaseUser | AnonymousUser


def documents_for(user: User) -> QuerySet[Document]:
    return Document.objects.filter(owner_id=user.pk).prefetch_related(
        Prefetch(
            "ingestion_runs",
            queryset=IngestionRun.objects.order_by("-created_at", "-id"),
            to_attr="ingestion_runs_newest_first",
        )
    )


def get_document(user: User, document_id: UUID) -> Document:
    try:
        return documents_for(user).get(pk=document_id)
    except Document.DoesNotExist as exc:
        raise ResourceNotFound("Document not found.") from exc


def ingestion_runs_for(user: User) -> QuerySet[IngestionRun]:
    return IngestionRun.objects.filter(document__owner_id=user.pk).select_related("document")


def get_ingestion_run(user: User, ingestion_run_id: UUID) -> IngestionRun:
    try:
        return ingestion_runs_for(user).get(pk=ingestion_run_id)
    except IngestionRun.DoesNotExist as exc:
        raise ResourceNotFound("Ingestion run not found.") from exc


def get_successful_ingestion_run(user: User, ingestion_run_id: UUID) -> IngestionRun:
    run = get_ingestion_run(user, ingestion_run_id)
    if run.status != ProcessingStatus.SUCCEEDED:
        raise IngestionNotReady(
            f"Ingestion run is {run.status}; extracted structure is only available after it "
            "succeeds.",
            details={"status": run.status},
        )
    return run


def latest_successful_ingestion(document: Document) -> IngestionRun | None:
    return (
        IngestionRun.objects.filter(document=document, status=ProcessingStatus.SUCCEEDED)
        .order_by("-completed_at", "-id")
        .first()
    )


def sections_of(run: IngestionRun) -> QuerySet[Section]:
    return Section.objects.filter(ingestion_run=run).order_by("position")


def get_section(run: IngestionRun, section_id: UUID) -> Section:
    try:
        return sections_of(run).get(pk=section_id)
    except Section.DoesNotExist as exc:
        raise ResourceNotFound("Section not found.") from exc


def text_blocks_of(section: Section) -> QuerySet[TextBlock]:
    return TextBlock.objects.filter(section=section).order_by("position")

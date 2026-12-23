"""Thin background task entry points; all behaviour lives in ``services``."""

from uuid import UUID

from django.tasks import task

from apps.documents import services


@task()
def ingest_document_task(ingestion_run_id: str) -> None:
    services.run_ingestion(UUID(ingestion_run_id))

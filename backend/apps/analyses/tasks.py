"""Thin background task entry points; all behaviour lives in ``services``."""

from uuid import UUID

from django.tasks import task

from apps.analyses import services


@task()
def analyze_document_task(analysis_run_id: str) -> None:
    services.run_analysis(UUID(analysis_run_id))

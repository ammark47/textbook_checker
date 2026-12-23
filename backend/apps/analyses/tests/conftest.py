from collections.abc import Callable
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.analyses import services
from apps.analyses.models import AnalysisRun
from apps.core.models import ProcessingStatus
from apps.documents import services as document_services
from apps.documents.models import Document
from engine.evaluation.fixtures import load_book
from engine.evaluation.runner import DEFAULT_FIXTURES
from engine.tests.fixtures.builders import build_docx

type Analyze = Callable[..., AnalysisRun]


@pytest.fixture(scope="session")
def chemistry_docx() -> bytes:
    """Fixture 17: the mole is used before its definition, electronegativity is never
    explained, and a reference points to a missing section 1.4."""
    return build_docx(load_book(DEFAULT_FIXTURES / "17_mixed_issues_chemistry.toml"))


@pytest.fixture
def ingested_document(user: User, chemistry_docx: bytes) -> Document:
    document, run = document_services.upload_document(
        owner=user,
        uploaded_file=SimpleUploadedFile("chemistry.docx", chemistry_docx),
        enqueue=False,
    )
    document_services.run_ingestion(run.pk)
    run.refresh_from_db()
    assert run.status == ProcessingStatus.SUCCEEDED, run.error_message
    return document


@pytest.fixture
def analyze(ingested_document: Document) -> Analyze:
    """Request and execute an analysis inline, as a worker would."""

    def run(document: Document | None = None, **request: Any) -> AnalysisRun:
        analysis, _ = services.request_analysis(
            document=document or ingested_document, enqueue=False, **request
        )
        services.run_analysis(analysis.pk)
        analysis.refresh_from_db()
        return analysis

    return run


@pytest.fixture
def analysis(analyze: Analyze) -> AnalysisRun:
    run = analyze()
    assert run.status == ProcessingStatus.SUCCEEDED, run.error_message
    return run

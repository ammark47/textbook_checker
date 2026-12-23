import pytest
from django.db import IntegrityError, transaction

from apps.core.models import ProcessingStatus
from apps.documents.models import IngestionRun, TextBlock, document_upload_path
from apps.documents.tests.factories import (
    DocumentFactory,
    IngestionRunFactory,
    SectionFactory,
    TextBlockFactory,
)

pytestmark = pytest.mark.django_db


def test_upload_path_uses_identifiers_not_client_filename() -> None:
    document = DocumentFactory.build()

    path = document_upload_path(document, "../../etc/My Book.PDF")

    assert path == f"documents/{document.owner_id}/{document.id}/original.pdf"


def test_only_one_active_ingestion_per_document_and_parser() -> None:
    run = IngestionRunFactory(status=ProcessingStatus.QUEUED)

    with pytest.raises(IntegrityError), transaction.atomic():
        IngestionRunFactory(document=run.document, status=ProcessingStatus.QUEUED)

    # Finished runs do not block new ones.
    IngestionRun.objects.filter(pk=run.pk).update(status=ProcessingStatus.SUCCEEDED)
    IngestionRunFactory(document=run.document, status=ProcessingStatus.QUEUED)


def test_running_run_requires_attempt_token() -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        IngestionRunFactory(status=ProcessingStatus.RUNNING, attempt_token=None)


@pytest.mark.usefixtures("immediate_constraints")
def test_text_block_cannot_reference_section_from_another_run() -> None:
    section = SectionFactory()
    unrelated_run = IngestionRunFactory(status=ProcessingStatus.SUCCEEDED)

    with pytest.raises(IntegrityError, match="textblock_section_same_run_fk"), transaction.atomic():
        TextBlockFactory(section=section, ingestion_run=unrelated_run)


def test_deleting_document_cascades_in_database() -> None:
    block = TextBlockFactory()
    document = block.ingestion_run.document

    document.delete()

    assert not TextBlock.objects.filter(pk=block.pk).exists()
    assert not IngestionRun.objects.filter(pk=block.ingestion_run_id).exists()

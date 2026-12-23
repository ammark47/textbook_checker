from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import InMemoryStorage
from django.core.management import CommandError, call_command
from django.utils import timezone
from rest_framework.authtoken.models import Token

from apps.core.models import ProcessingStatus
from apps.documents.models import IngestionRun
from apps.documents.tests.factories import DocumentFactory

pytestmark = pytest.mark.django_db


def test_create_api_user_prints_token(capsys: pytest.CaptureFixture[str]) -> None:
    call_command("create_api_user", "author", "--password", "a-long-unique-passphrase-42")

    token = Token.objects.get(user__username="author")
    assert token.key in capsys.readouterr().out


def test_create_api_user_rejects_weak_password() -> None:
    with pytest.raises(CommandError):
        call_command("create_api_user", "author", "--password", "123")


def test_ingest_document_now(
    user: Any, tmp_path: Path, textbook_pdf: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "linear-algebra.pdf"
    path.write_bytes(textbook_pdf)

    call_command("ingest_document", str(path), "--user", user.username, "--now")

    run = IngestionRun.objects.get()
    assert run.status == ProcessingStatus.SUCCEEDED
    assert run.document.title == "linear-algebra"
    assert "sections" in capsys.readouterr().out


def test_ingest_document_reports_rejections(user: Any, tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_bytes(b"not a textbook")

    with pytest.raises(CommandError, match="unsupported_format"):
        call_command("ingest_document", str(path), "--user", user.username)


def test_cleanup_orphaned_files_is_a_dry_run_unless_asked(
    user: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    storage = InMemoryStorage()
    kept = DocumentFactory(owner=user)
    assert kept.file.name is not None
    storage.save(kept.file.name, ContentFile(b"%PDF-1.7"))
    orphan = storage.save("documents/someone/lost/original.pdf", ContentFile(b"%PDF-1.7"))
    recent = storage.save("documents/someone/uploading/original.pdf", ContentFile(b"%PDF-1.7"))
    long_ago = timezone.now() - timedelta(hours=2)

    def modified(name: str) -> datetime:
        return timezone.now() if name == recent else long_ago

    with (
        mock.patch("apps.documents.storage.get_document_storage", return_value=storage),
        mock.patch.object(storage, "get_modified_time", side_effect=modified),
    ):
        call_command("cleanup_orphaned_files")
        assert storage.exists(orphan)
        dry_run = capsys.readouterr().out
        assert orphan in dry_run
        assert recent not in dry_run
        assert "Found (dry run" in dry_run

        call_command("cleanup_orphaned_files", "--delete")

    assert not storage.exists(orphan)
    assert storage.exists(recent)
    assert storage.exists(kept.file.name)
    assert "Deleted 1 orphaned file(s)." in capsys.readouterr().out


def test_recover_processing_jobs_runs(capsys: pytest.CaptureFixture[str]) -> None:
    call_command("recover_processing_jobs")

    output = capsys.readouterr().out
    assert "ingestion: requeued=0" in output
    assert "analysis: requeued=0" in output

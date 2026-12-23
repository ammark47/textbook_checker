"""Access to stored originals through the Storage API only (no local filesystem assumptions)."""

import hashlib
import logging
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import IO

from django.core.files import File
from django.core.files.storage import Storage
from django.utils import timezone

from apps.documents.exceptions import StoredFileIntegrityError
from apps.documents.models import DOCUMENT_ROOT, Document, get_document_storage

logger = logging.getLogger(__name__)

_CHUNK_SIZE = 1024 * 1024
# Parsers need a seekable stream; small files stay in memory, large ones spill to disk.
_SPOOL_MAX_MEMORY = 32 * 1024 * 1024


def sha256_of(file: File[bytes] | IO[bytes]) -> str:
    digest = hashlib.sha256()
    if isinstance(file, File):
        for chunk in file.chunks(_CHUNK_SIZE):
            digest.update(chunk)
    else:
        for chunk in iter(lambda: file.read(_CHUNK_SIZE), b""):
            digest.update(chunk)
    file.seek(0)
    return digest.hexdigest()


@contextmanager
def open_verified_copy(document: Document) -> Iterator[IO[bytes]]:
    """Yield a seekable local copy of the stored original after verifying its checksum.

    Works for any storage backend (filesystem, in-memory, S3-compatible) because it only
    relies on ``Storage.open``. Raises FileNotFoundError when the stored file is gone.
    """
    storage = document.file.storage
    if not document.file.name:
        raise FileNotFoundError(f"Document {document.pk} has no stored file.")
    with (
        storage.open(document.file.name, "rb") as source,
        tempfile.SpooledTemporaryFile(max_size=_SPOOL_MAX_MEMORY) as copy,
    ):
        digest = hashlib.sha256()
        for chunk in iter(lambda: source.read(_CHUNK_SIZE), b""):
            digest.update(chunk)
            copy.write(chunk)
        if digest.hexdigest() != document.checksum:
            raise StoredFileIntegrityError(
                "The stored document does not match the checksum recorded at upload."
            )
        copy.seek(0)
        yield copy


def _walk(storage: Storage, directory: str) -> Iterator[str]:
    try:
        directories, files = storage.listdir(directory)
    except FileNotFoundError:
        return
    for name in files:
        yield f"{directory}/{name}"
    for child in directories:
        yield from _walk(storage, f"{directory}/{child}")


def find_orphaned_files(*, older_than: timedelta, storage: Storage | None = None) -> list[str]:
    """Stored originals that no Document references.

    Files younger than ``older_than`` are skipped: an upload writes its file before the
    database transaction that creates the Document commits.
    """
    storage = storage or get_document_storage()
    referenced = set(Document.objects.values_list("file", flat=True))
    cutoff = timezone.now() - older_than
    return sorted(
        name
        for name in _walk(storage, DOCUMENT_ROOT)
        if name not in referenced and storage.get_modified_time(name) < cutoff
    )


def delete_stored_file(name: str, storage: Storage | None = None) -> None:
    """Delete a stored original; failures are logged and left for orphan cleanup."""
    storage = storage or get_document_storage()
    try:
        storage.delete(name)
    except OSError:
        logger.exception(
            "Failed to delete stored document; run cleanup_orphaned_files to retry.",
            extra={"storage_name": name},
        )

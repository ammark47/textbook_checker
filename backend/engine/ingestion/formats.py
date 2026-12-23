"""Format detection from content (never from filenames or client headers) and archive safety."""

import zipfile
from typing import IO

from engine.ingestion.configuration import IngestionConfiguration
from engine.ingestion.errors import (
    EncryptedDocumentError,
    MalformedDocumentError,
    ResourceLimitError,
    UnsupportedFormatError,
)
from engine.ingestion.schemas import DocumentFormat

_PDF_MAGIC = b"%PDF-"
_ZIP_MAGIC = b"PK\x03\x04"
# Encrypted OOXML files are wrapped in an OLE compound file, as are legacy .doc files.
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_PDF_HEADER_SEARCH_BYTES = 1024


def detect_format(stream: IO[bytes]) -> DocumentFormat:
    """Identify the document format by inspecting its content. Restores the stream position."""
    start = stream.tell()
    try:
        header = stream.read(_PDF_HEADER_SEARCH_BYTES)
        if not header:
            raise UnsupportedFormatError("The file is empty.")
        # The PDF specification allows leading garbage before the header.
        if _PDF_MAGIC in header:
            return DocumentFormat.PDF
        if header.startswith(_OLE_MAGIC):
            raise EncryptedDocumentError(
                "The file is an OLE compound document: either a password-protected Office "
                "file or a legacy .doc file. Remove the password or save it as .docx."
            )
        if header.startswith(_ZIP_MAGIC):
            stream.seek(start)
            try:
                with zipfile.ZipFile(stream) as archive:
                    names = set(archive.namelist())
            except zipfile.BadZipFile as exc:
                raise MalformedDocumentError("The ZIP container is corrupt.") from exc
            if "word/document.xml" in names:
                return DocumentFormat.DOCX
            raise UnsupportedFormatError("The ZIP archive is not a Word (.docx) document.")
        raise UnsupportedFormatError("Only text-based PDF and DOCX documents are supported.")
    finally:
        stream.seek(start)


def check_archive_limits(stream: IO[bytes], config: IngestionConfiguration) -> None:
    """Reject ZIP-based documents that would expand to excessive sizes (decompression bombs).

    Relies on the declared sizes in the central directory; python-docx only ever reads the
    declared members, and zipfile verifies sizes/CRCs while decompressing.
    """
    start = stream.tell()
    try:
        with zipfile.ZipFile(stream) as archive:
            members = archive.infolist()
            if len(members) > config.max_archive_entries:
                raise ResourceLimitError(
                    f"The archive contains {len(members)} entries "
                    f"(limit {config.max_archive_entries})."
                )
            total_uncompressed = sum(member.file_size for member in members)
            total_compressed = sum(member.compress_size for member in members) or 1
            if total_uncompressed > config.max_uncompressed_bytes:
                raise ResourceLimitError(
                    f"The document expands to {total_uncompressed} bytes "
                    f"(limit {config.max_uncompressed_bytes})."
                )
            for member in members:
                ratio = member.file_size / max(member.compress_size, 1)
                if member.file_size > 1024 * 1024 and ratio > config.max_compression_ratio:
                    raise ResourceLimitError(
                        f"Archive member {member.filename!r} has a suspicious compression "
                        f"ratio of {ratio:.0f}:1."
                    )
            if total_uncompressed / total_compressed > config.max_compression_ratio:
                raise ResourceLimitError("The archive has a suspicious overall compression ratio.")
    except zipfile.BadZipFile as exc:
        raise MalformedDocumentError("The ZIP container is corrupt.") from exc
    finally:
        stream.seek(start)

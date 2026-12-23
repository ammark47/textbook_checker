import io
import zipfile

import pytest

from engine.ingestion.configuration import IngestionConfiguration
from engine.ingestion.errors import (
    EncryptedDocumentError,
    MalformedDocumentError,
    ResourceLimitError,
    UnsupportedFormatError,
)
from engine.ingestion.formats import check_archive_limits, detect_format
from engine.ingestion.schemas import DocumentFormat
from engine.tests.fixtures.builders import build_empty_docx


def test_detects_pdf_even_with_leading_bytes() -> None:
    stream = io.BytesIO(b"\x00\x00junk%PDF-1.7\n...")

    assert detect_format(stream) == DocumentFormat.PDF
    assert stream.tell() == 0


def test_detects_docx_by_archive_contents() -> None:
    assert detect_format(io.BytesIO(build_empty_docx())) == DocumentFormat.DOCX


def test_rejects_zip_that_is_not_docx() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("hello.txt", "hi")

    with pytest.raises(UnsupportedFormatError):
        detect_format(io.BytesIO(buffer.getvalue()))


def test_rejects_ole_container_as_encrypted_or_legacy() -> None:
    with pytest.raises(EncryptedDocumentError):
        detect_format(io.BytesIO(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100))


@pytest.mark.parametrize("content", [b"", b"plain text file", b"PK\x03\x04corrupt"])
def test_rejects_unsupported_or_corrupt_content(content: bytes) -> None:
    with pytest.raises((UnsupportedFormatError, MalformedDocumentError)):
        detect_format(io.BytesIO(content))


def test_archive_limits_reject_decompression_bombs() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"\x00" * (5 * 1024 * 1024))

    with pytest.raises(ResourceLimitError):
        check_archive_limits(buffer, IngestionConfiguration(max_compression_ratio=50))


def test_archive_limits_reject_excessive_uncompressed_size() -> None:
    with pytest.raises(ResourceLimitError):
        check_archive_limits(
            io.BytesIO(build_empty_docx()), IngestionConfiguration(max_uncompressed_bytes=10)
        )

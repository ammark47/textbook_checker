"""Ingestion entry point: detect format, parse, reconstruct structure, validate usefulness."""

import logging
import time
from typing import IO

from engine.ingestion import PARSER_VERSION
from engine.ingestion.configuration import IngestionConfiguration
from engine.ingestion.errors import EmptyDocumentError, OcrRequiredError
from engine.ingestion.formats import detect_format
from engine.ingestion.parsers import DocumentParser, ProgressCallback
from engine.ingestion.parsers.docx import DocxParser
from engine.ingestion.parsers.pdf import PdfParser
from engine.ingestion.schemas import (
    BlockKind,
    DocumentFormat,
    IngestedDocument,
    ParsedDocument,
)
from engine.ingestion.structure import build_document

logger = logging.getLogger(__name__)

PARSERS: dict[DocumentFormat, DocumentParser] = {
    DocumentFormat.PDF: PdfParser(),
    DocumentFormat.DOCX: DocxParser(),
}

# Fraction of image-only pages above which a PDF is treated as scanned.
_SCANNED_PAGE_RATIO = 0.5


def _ensure_usable(
    parsed: ParsedDocument, document: IngestedDocument, config: IngestionConfiguration
) -> None:
    """Refuse to report success when little or no usable text was extracted."""
    pages = parsed.page_count or 1
    characters = sum(
        len(block.normalized_text)
        for block in document.blocks
        if block.is_substantive or block.kind == BlockKind.HEADING
    )
    has_images = bool(parsed.pages_with_images) or bool(parsed.statistics.get("has_images"))
    image_only_pages = len(parsed.pages_with_images - parsed.pages_with_text)

    if parsed.format == DocumentFormat.PDF and image_only_pages > pages * _SCANNED_PAGE_RATIO:
        raise OcrRequiredError(
            f"{image_only_pages} of {pages} pages contain only images. The document appears "
            "to be scanned and requires OCR, which is not supported."
        )
    minimum = max(config.min_total_characters, config.min_characters_per_page * pages // 4)
    if characters < minimum:
        if has_images:
            raise OcrRequiredError(
                "Almost no text could be extracted, but the document contains images. It "
                "appears to be scanned or image-based and requires OCR."
            )
        raise EmptyDocumentError(
            f"Only {characters} characters of usable text were extracted (minimum {minimum})."
        )


def ingest(
    stream: IO[bytes],
    config: IngestionConfiguration | None = None,
    progress: ProgressCallback | None = None,
) -> IngestedDocument:
    """Parse a seekable binary stream into a structured, normalized document.

    Raises a subclass of ``engine.ingestion.errors.IngestionError`` for documents that cannot
    be ingested (malformed, encrypted, scanned, empty, or exceeding limits).
    """
    config = config or IngestionConfiguration()
    document_format = detect_format(stream)
    started = time.perf_counter()
    parsed = PARSERS[document_format].parse(stream, config, progress)
    extracted = time.perf_counter()
    if progress is not None:
        progress("structuring", 0)
    document = build_document(parsed, config, PARSER_VERSION)
    _ensure_usable(parsed, document, config)
    finished = time.perf_counter()
    logger.info(
        "Document ingested.",
        extra={
            "format": document_format.value,
            "pages": document.page_count,
            "sections": len(document.sections),
            "blocks": len(document.blocks),
            "words": document.word_count,
            "extraction_seconds": round(extracted - started, 3),
            "structuring_seconds": round(finished - extracted, 3),
        },
    )
    return document

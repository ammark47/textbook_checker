"""Text-based PDF parsing.

pypdf provides document-level information (encryption, page count, outline, metadata) cheaply;
pdfplumber provides positioned words with font information used for layout reconstruction.

Layout reconstruction per page:
1. Detect a two-column gutter from horizontal word coverage.
2. Group words into rows by vertical position; rows crossing the gutter are full-width.
3. Emit lines in reading order (full-width rows, then left column, then right column, per band).
4. Merge lines into paragraphs using vertical gaps, indentation, and font changes.
   Glossary entries are split later from bold headwords; body paragraphs stay intact.

Unsupported: OCR of scanned pages, more than two columns, rotated text, and tables (table cells
are extracted as ordinary lines).

Word extraction uses a tight horizontal gap. pdfplumber's default ``x_tolerance=3`` joins
characters that belong to separate words in many textbooks (``2.3Confronting``,
``(AD)andaggregate``). Punctuation is not used as a split point, because that would break
section numbers such as ``2.3``.
"""

import itertools
import logging
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from typing import IO, Any

import pdfplumber
from pdfminer.pdfparser import PDFSyntaxError
from pdfminer.psparser import PSException
from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError, PdfReadError

from engine.ingestion.configuration import IngestionConfiguration
from engine.ingestion.errors import (
    EncryptedDocumentError,
    MalformedDocumentError,
    PageLimitExceededError,
)
from engine.ingestion.parsers import ProgressCallback
from engine.ingestion.schemas import (
    DocumentFormat,
    ExtractionWarning,
    OutlineEntry,
    ParsedDocument,
    RawBlock,
)

logger = logging.getLogger(__name__)

_BOLD_MARKERS = ("bold", "black", "heavy", "semibold", "demi")
_ITALIC_MARKERS = ("italic", "oblique")
_ROW_TOLERANCE = 2.5
_GUTTER_SEARCH = (0.3, 0.7)
_MIN_GUTTER_WIDTH_RATIO = 0.015
_FAILED_PAGE_LIMIT_RATIO = 0.5
# Points. Default pdfplumber value is 3, which glues tightly spaced textbook words.
_WORD_X_TOLERANCE = 1


@dataclass(slots=True)
class _Line:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    font_size: float
    bold: bool
    italic: bool
    starts_bold: bool
    emphasis_spans: tuple[dict[str, int | bool], ...]

    @property
    def height(self) -> float:
        return max(self.bottom - self.top, 1.0)


def _is_bold(fontname: str) -> bool:
    lowered = fontname.lower()
    return any(marker in lowered for marker in _BOLD_MARKERS)


def _is_italic(fontname: str) -> bool:
    lowered = fontname.lower()
    return any(marker in lowered for marker in _ITALIC_MARKERS)


def _merge_emphasis(
    spans: list[dict[str, int | bool]], text: str = ""
) -> tuple[dict[str, int | bool], ...]:
    merged: list[dict[str, int | bool]] = []
    for span in spans:
        gap = text[int(merged[-1]["end"]) : int(span["start"])] if merged and text else ""
        adjacent = merged and (merged[-1]["end"] == span["start"] or gap == " ")
        if (
            adjacent
            and merged[-1]["bold"] == span["bold"]
            and merged[-1]["italic"] == span["italic"]
        ):
            merged[-1]["end"] = span["end"]
        else:
            merged.append(dict(span))
    return tuple(merged)


def _make_line(words: Sequence[dict[str, Any]]) -> _Line:
    ordered = sorted(words, key=lambda word: word["x0"])
    sizes = [float(word.get("size", 0.0)) for word in ordered]
    bold_count = sum(1 for word in ordered if _is_bold(str(word.get("fontname", ""))))
    italic_count = sum(1 for word in ordered if _is_italic(str(word.get("fontname", ""))))
    parts: list[str] = []
    spans: list[dict[str, int | bool]] = []
    offset = 0
    for index, word in enumerate(ordered):
        if index:
            parts.append(" ")
            offset += 1
        text = str(word["text"])
        fontname = str(word.get("fontname", ""))
        bold = _is_bold(fontname)
        italic = _is_italic(fontname)
        if bold or italic:
            spans.append(
                {"start": offset, "end": offset + len(text), "bold": bold, "italic": italic}
            )
        parts.append(text)
        offset += len(text)
    return _Line(
        text="".join(parts),
        x0=min(float(word["x0"]) for word in ordered),
        x1=max(float(word["x1"]) for word in ordered),
        top=min(float(word["top"]) for word in ordered),
        bottom=max(float(word["bottom"]) for word in ordered),
        font_size=round(statistics.median(sizes), 1) if sizes else 0.0,
        bold=bold_count > len(ordered) / 2,
        italic=italic_count > len(ordered) / 2,
        starts_bold=bool(ordered) and _is_bold(str(ordered[0].get("fontname", ""))),
        emphasis_spans=_merge_emphasis(spans, "".join(parts)),
    )


def _group_rows(words: Sequence[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    rows: list[list[dict[str, Any]]] = []
    for word in sorted(words, key=lambda w: (round(float(w["top"]), 1), float(w["x0"]))):
        if rows and abs(float(rows[-1][0]["top"]) - float(word["top"])) <= _ROW_TOLERANCE:
            rows[-1].append(word)
        else:
            rows.append([word])
    return rows


def _find_gutter(words: Sequence[dict[str, Any]], width: float) -> float | None:
    """Return the x coordinate of a vertical gutter separating two columns, if any."""
    if len(words) < 40 or width <= 0:
        return None
    bin_size = 2.0
    bins = [0] * (int(width / bin_size) + 1)
    for word in words:
        for index in range(int(float(word["x0"]) / bin_size), int(float(word["x1"]) / bin_size)):
            if 0 <= index < len(bins):
                bins[index] += 1
    allowance = max(1, len(words) // 200)
    low, high = (int(width * bound / bin_size) for bound in _GUTTER_SEARCH)
    best: tuple[int, int] | None = None
    run_start: int | None = None
    for index in range(low, high + 1):
        if bins[index] <= allowance:
            run_start = index if run_start is None else run_start
            if best is None or (index - run_start) > (best[1] - best[0]):
                best = (run_start, index)
        else:
            run_start = None
    if best is None or (best[1] - best[0] + 1) * bin_size < width * _MIN_GUTTER_WIDTH_RATIO:
        return None
    gutter = (best[0] + best[1] + 1) * bin_size / 2
    left = sum(1 for word in words if float(word["x1"]) <= gutter)
    right = sum(1 for word in words if float(word["x0"]) >= gutter)
    if min(left, right) < len(words) * 0.2:
        return None
    return gutter


def _reading_order_lines(words: Sequence[dict[str, Any]], width: float) -> list[list[_Line]]:
    """Return line sequences (one per column segment) in reading order."""
    rows = _group_rows(words)
    gutter = _find_gutter(words, width)
    if gutter is None:
        return [[_make_line(row) for row in rows]]

    segments: list[list[_Line]] = []
    left: list[_Line] = []
    right: list[_Line] = []

    def flush() -> None:
        for column in (left, right):
            if column:
                segments.append(list(column))
                column.clear()

    for row in rows:
        crossing = any(float(w["x0"]) < gutter < float(w["x1"]) for w in row)
        if crossing:
            flush()
            segments.append([_make_line(row)])
            continue
        left_words = [w for w in row if float(w["x1"]) <= gutter]
        right_words = [w for w in row if float(w["x0"]) >= gutter]
        if left_words:
            left.append(_make_line(left_words))
        if right_words:
            right.append(_make_line(right_words))
    flush()
    return segments


def _paragraphs(lines: list[_Line]) -> list[list[_Line]]:
    if not lines:
        return []
    gaps = [
        max(current.top - previous.bottom, 0.0) for previous, current in itertools.pairwise(lines)
    ]
    typical_gap = statistics.median(gaps) if gaps else 0.0
    column_left = min(line.x0 for line in lines)
    column_right = max(line.x1 for line in lines)
    column_width = max(column_right - column_left, 1.0)

    paragraphs: list[list[_Line]] = [[lines[0]]]
    for previous, current in itertools.pairwise(lines):
        gap = current.top - previous.bottom
        size_changed = abs(current.font_size - previous.font_size) > 0.8
        weight_changed = current.bold != previous.bold
        large_gap = gap > max(typical_gap * 1.6 + 1.0, previous.height * 0.6)
        indented = current.x0 - column_left > max(previous.font_size * 0.8, 6.0)
        previous_short = previous.x1 < column_right - column_width * 0.15
        sentence_end = previous.text.rstrip().endswith((".", "?", "!", ":"))
        if (
            size_changed
            or weight_changed
            or large_gap
            or (indented and previous_short)
            or (previous_short and sentence_end)
        ):
            paragraphs.append([current])
        else:
            paragraphs[-1].append(current)
    return paragraphs


def _raw_block(lines: list[_Line], page_number: int, page_height: float) -> RawBlock:
    sizes = [line.font_size for line in lines]
    spans: list[dict[str, int | bool]] = []
    offset = 0
    for index, line in enumerate(lines):
        if index:
            offset += 1
        for span in line.emphasis_spans:
            spans.append(
                {
                    "start": int(span["start"]) + offset,
                    "end": int(span["end"]) + offset,
                    "bold": bool(span["bold"]),
                    "italic": bool(span["italic"]),
                }
            )
        offset += len(line.text)
    return RawBlock(
        text="\n".join(line.text for line in lines),
        page_number=page_number,
        font_size=max(set(sizes), key=sizes.count),
        bold=all(line.bold for line in lines),
        italic=all(line.italic for line in lines),
        starts_bold=lines[0].starts_bold,
        emphasis_spans=_merge_emphasis(spans, "\n".join(line.text for line in lines)),
        relative_top=min(line.top for line in lines) / page_height if page_height else None,
        relative_bottom=max(line.bottom for line in lines) / page_height if page_height else None,
        line_count=len(lines),
        locator={
            "page": page_number,
            "bbox": [
                round(min(line.x0 for line in lines), 1),
                round(min(line.top for line in lines), 1),
                round(max(line.x1 for line in lines), 1),
                round(max(line.bottom for line in lines), 1),
            ],
            "starts_bold_lines": [line.starts_bold for line in lines],
            "line_x0s": [round(line.x0, 1) for line in lines],
        },
    )


def _outline(reader: PdfReader) -> list[OutlineEntry]:
    entries: list[OutlineEntry] = []

    def walk(items: list[Any], level: int) -> None:
        for item in items:
            if isinstance(item, list):
                walk(item, level + 1)
                continue
            try:
                index = reader.get_destination_page_number(item)
            except PdfReadError, KeyError, ValueError, AttributeError:
                index = None
            page = index + 1 if index is not None else None
            title = str(getattr(item, "title", "") or "").strip()
            if title:
                entries.append(OutlineEntry(level=level, title=title, page_number=page))

    try:
        walk(list(reader.outline), 1)
    except (PdfReadError, KeyError, ValueError, AttributeError) as exc:
        logger.info("PDF outline could not be read.", extra={"error": type(exc).__name__})
    return entries


def _open_reader(stream: IO[bytes]) -> tuple[PdfReader, str | None]:
    try:
        reader = PdfReader(stream)
        password: str | None = None
        if reader.is_encrypted:
            # Many PDFs are encrypted only with an owner password (permissions) and open with an
            # empty user password; anything else requires a password we do not have.
            if not reader.decrypt(""):
                raise EncryptedDocumentError("The PDF is password protected.")
            password = ""
        _ = len(reader.pages)
    except FileNotDecryptedError as exc:
        raise EncryptedDocumentError("The PDF is password protected.") from exc
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise MalformedDocumentError(f"The PDF could not be read: {exc}") from exc
    return reader, password


class PdfParser:
    format = DocumentFormat.PDF

    def parse(
        self,
        stream: IO[bytes],
        config: IngestionConfiguration,
        progress: ProgressCallback | None = None,
    ) -> ParsedDocument:
        reader, password = _open_reader(stream)
        page_count = len(reader.pages)
        if page_count > config.max_pages:
            raise PageLimitExceededError(
                f"The PDF has {page_count} pages (limit {config.max_pages})."
            )
        title = None
        try:
            if reader.metadata and reader.metadata.title:
                title = str(reader.metadata.title).strip() or None
        except PdfReadError:
            title = None
        outline = _outline(reader)

        blocks: list[RawBlock] = []
        warnings: list[ExtractionWarning] = []
        failed_pages: list[int] = []
        pages_with_images: set[int] = set()
        pages_with_text: set[int] = set()
        columns_detected = 0

        stream.seek(0)
        try:
            # pdfplumber's annotations list concrete stream classes; any binary file object works.
            with pdfplumber.open(stream, password=password) as pdf:  # type: ignore[arg-type]
                for page_index, page in enumerate(pdf.pages):
                    page_number = page_index + 1
                    try:
                        words = page.extract_words(
                            extra_attrs=["fontname", "size"],
                            keep_blank_chars=False,
                            x_tolerance=_WORD_X_TOLERANCE,
                            split_at_punctuation=False,
                        )
                        if page.images:
                            pages_with_images.add(page_number)
                        if words:
                            pages_with_text.add(page_number)
                        segments = _reading_order_lines(words, float(page.width))
                        columns_detected += 1 if len(segments) > 1 else 0
                        for segment in segments:
                            for paragraph in _paragraphs(segment):
                                blocks.append(
                                    _raw_block(paragraph, page_number, float(page.height))
                                )
                    except (PDFSyntaxError, PSException, ValueError, KeyError, TypeError) as exc:
                        failed_pages.append(page_number)
                        logger.warning(
                            "PDF page extraction failed.",
                            extra={"page": page_number, "error": type(exc).__name__},
                        )
                    finally:
                        page.close()
                    if progress is not None and (page_index % 10 == 0 or page_number == page_count):
                        progress("extracting", int(page_number / page_count * 100))
        except (PDFSyntaxError, PSException) as exc:
            raise MalformedDocumentError(f"The PDF could not be parsed: {exc}") from exc

        if failed_pages:
            if len(failed_pages) > page_count * _FAILED_PAGE_LIMIT_RATIO:
                raise MalformedDocumentError(
                    f"Text extraction failed on {len(failed_pages)} of {page_count} pages."
                )
            warnings.append(
                ExtractionWarning(
                    code="PAGE_EXTRACTION_FAILED",
                    message="Text could not be extracted from some pages.",
                    pages=tuple(failed_pages),
                )
            )

        image_only_pages = sorted(pages_with_images - pages_with_text)
        if image_only_pages:
            warnings.append(
                ExtractionWarning(
                    code="IMAGE_ONLY_PAGES",
                    message="Some pages contain only images; their content requires OCR.",
                    pages=tuple(image_only_pages),
                )
            )

        return ParsedDocument(
            format=DocumentFormat.PDF,
            page_count=page_count,
            blocks=blocks,
            outline=outline,
            title=title,
            pages_with_images=frozenset(pages_with_images),
            pages_with_text=frozenset(pages_with_text),
            warnings=warnings,
            statistics={
                "outline_entries": len(outline),
                "multi_column_pages": columns_detected,
            },
        )

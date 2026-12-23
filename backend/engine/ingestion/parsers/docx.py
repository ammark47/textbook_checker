"""DOCX parsing with python-docx.

Reading order follows the document body (paragraphs and tables interleaved). Structure comes
from paragraph styles ("Heading N", "TOC N", list styles), explicit outline levels, and
numbering. DOCX has no fixed pagination: page numbers are estimated from explicit and
last-rendered page breaks when present, and are otherwise unavailable. Headers, footers,
footnotes, comments, and text boxes are not extracted.
"""

import re
from typing import IO
from xml.etree.ElementTree import ParseError

import docx
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml.etree import XMLSyntaxError

from engine.ingestion.configuration import IngestionConfiguration
from engine.ingestion.errors import MalformedDocumentError
from engine.ingestion.formats import check_archive_limits
from engine.ingestion.parsers import ProgressCallback
from engine.ingestion.schemas import DocumentFormat, ExtractionWarning, ParsedDocument, RawBlock

_HEADING_STYLE = re.compile(r"^heading\s*(\d)$", re.IGNORECASE)
_LIST_STYLE = re.compile(r"^list", re.IGNORECASE)
_PAGE_BREAK_XPATH = './/w:br[@w:type="page"] | .//w:lastRenderedPageBreak'


def _outline_level(paragraph: Paragraph) -> int | None:
    values = paragraph._p.xpath("./w:pPr/w:outlineLvl/@w:val")
    if values:
        level = int(values[0])
        # Level 9 means "body text" in WordprocessingML.
        return level + 1 if level < 9 else None
    return None


def _style_name(paragraph: Paragraph) -> str | None:
    style = paragraph.style
    return style.name if style is not None and style.name else None


def _heading_level(paragraph: Paragraph, style_name: str | None) -> int | None:
    if style_name:
        match = _HEADING_STYLE.match(style_name)
        if match:
            return int(match.group(1))
    return _outline_level(paragraph)


def _font_size(paragraph: Paragraph) -> float | None:
    sizes = [run.font.size.pt for run in paragraph.runs if run.font.size is not None]
    if sizes:
        return float(max(sizes))
    style = paragraph.style
    while style is not None:
        size = getattr(style.font, "size", None)
        if size is not None:
            return float(size.pt)
        style = style.base_style
    return None


def _style_flag(paragraph: Paragraph, attribute: str) -> bool:
    style = paragraph.style
    while style is not None:
        value = getattr(style.font, attribute, None)
        if value is not None:
            return bool(value)
        style = style.base_style
    return False


def _run_flag(run: object, paragraph: Paragraph, attribute: str) -> bool:
    value = getattr(run, attribute)
    if value is None:
        return _style_flag(paragraph, attribute)
    return bool(value)


def _is_bold(paragraph: Paragraph) -> bool:
    runs = [run for run in paragraph.runs if run.text.strip()]
    if not runs:
        return False
    return all(_run_flag(run, paragraph, "bold") for run in runs)


def _is_italic(paragraph: Paragraph) -> bool:
    runs = [run for run in paragraph.runs if run.text.strip()]
    if not runs:
        return False
    return all(_run_flag(run, paragraph, "italic") for run in runs)


def _emphasis_spans(paragraph: Paragraph) -> tuple[dict[str, int | bool], ...]:
    spans: list[dict[str, int | bool]] = []
    offset = 0
    for run in paragraph.runs:
        text = run.text
        bold = _run_flag(run, paragraph, "bold")
        italic = _run_flag(run, paragraph, "italic")
        if text and (bold or italic):
            spans.append(
                {"start": offset, "end": offset + len(text), "bold": bold, "italic": italic}
            )
        offset += len(text)
    merged: list[dict[str, int | bool]] = []
    for span in spans:
        if (
            merged
            and merged[-1]["end"] == span["start"]
            and merged[-1]["bold"] == span["bold"]
            and merged[-1]["italic"] == span["italic"]
        ):
            merged[-1]["end"] = span["end"]
        else:
            merged.append(span)
    return tuple(merged)


def _starts_bold(paragraph: Paragraph) -> bool:
    for run in paragraph.runs:
        if run.text.strip():
            return _run_flag(run, paragraph, "bold")
    return False


class DocxParser:
    format = DocumentFormat.DOCX

    def parse(
        self,
        stream: IO[bytes],
        config: IngestionConfiguration,
        progress: ProgressCallback | None = None,
    ) -> ParsedDocument:
        check_archive_limits(stream, config)
        try:
            document = docx.Document(stream)
        except (PackageNotFoundError, KeyError, ValueError, XMLSyntaxError, ParseError) as exc:
            raise MalformedDocumentError(f"The DOCX file could not be read: {exc}") from exc

        blocks: list[RawBlock] = []
        page_breaks = 0
        pages_with_images: set[int] = set()
        body = document.element.body
        children = list(body.iterchildren())
        for index, child in enumerate(children):
            tag = child.tag.rsplit("}", 1)[-1]
            page_number = page_breaks + 1
            if tag == "p":
                paragraph = Paragraph(child, document)
                if child.xpath(".//w:drawing | .//w:pict"):
                    pages_with_images.add(page_number)
                block: RawBlock | None
                block = self._paragraph_block(paragraph, index)
            elif tag == "tbl":
                block = self._table_block(Table(child, document), index)
            else:
                continue
            if block is not None:
                block.page_number = page_number
                blocks.append(block)
            page_breaks += len(child.xpath(_PAGE_BREAK_XPATH))
            if progress is not None and index % 200 == 0:
                progress("extracting", int(index / max(len(children), 1) * 100))

        paginated = page_breaks > 0
        if not paginated:
            for block in blocks:
                block.page_number = None

        warnings: list[ExtractionWarning] = []
        if not paginated:
            warnings.append(
                ExtractionWarning(
                    code="NO_PAGINATION",
                    message="The DOCX file contains no page breaks; page numbers are unavailable.",
                )
            )
        title = (document.core_properties.title or "").strip() or None
        return ParsedDocument(
            format=DocumentFormat.DOCX,
            page_count=page_breaks + 1 if paginated else None,
            blocks=blocks,
            title=title,
            pages_with_images=frozenset(pages_with_images if paginated else set()),
            pages_with_text=frozenset(),
            warnings=warnings,
            statistics={
                "body_elements": len(children),
                "has_images": bool(pages_with_images),
                "text_characters": sum(len(block.text) for block in blocks),
            },
        )

    @staticmethod
    def _paragraph_block(paragraph: Paragraph, body_index: int) -> RawBlock | None:
        text = paragraph.text
        if not text.strip():
            return None
        style_name = _style_name(paragraph)
        has_numbering = bool(paragraph._p.xpath("./w:pPr/w:numPr"))
        spans = _emphasis_spans(paragraph)
        return RawBlock(
            text=text,
            font_size=_font_size(paragraph),
            bold=_is_bold(paragraph),
            italic=_is_italic(paragraph),
            starts_bold=_starts_bold(paragraph),
            emphasis_spans=spans,
            declared_heading_level=_heading_level(paragraph, style_name),
            style_name=style_name,
            is_list_item=has_numbering or bool(style_name and _LIST_STYLE.match(style_name)),
            line_count=text.count("\n") + 1,
            locator={"body_index": body_index},
        )

    @staticmethod
    def _table_block(table: Table, body_index: int) -> RawBlock | None:
        rows: list[str] = []
        for row in table.rows:
            cells: list[str] = []
            for cell in row.cells:
                cell_text = cell.text.strip()
                # Merged cells are repeated by python-docx; keep each value once per row.
                if cell_text and (not cells or cells[-1] != cell_text):
                    cells.append(cell_text)
            if cells:
                rows.append(" | ".join(cells))
        if not rows:
            return None
        return RawBlock(
            text="\n".join(rows),
            style_name="Table",
            line_count=len(rows),
            locator={"body_index": body_index, "table": True},
        )

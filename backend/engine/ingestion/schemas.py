"""Data structures exchanged between ingestion stages and with the application layer.

Two levels exist:

* ``RawBlock``/``ParsedDocument``: what a format-specific parser extracted, with layout and
  style signals but no structural interpretation.
* ``Block``/``SectionNode``/``IngestedDocument``: the normalized, structured representation
  shared by every supported format and consumed by the analysis engine.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class DocumentFormat(StrEnum):
    PDF = "pdf"
    DOCX = "docx"


class BlockKind(StrEnum):
    HEADING = "HEADING"
    PARAGRAPH = "PARAGRAPH"
    LIST_ITEM = "LIST_ITEM"
    EXERCISE = "EXERCISE"
    EXAMPLE = "EXAMPLE"
    CAPTION = "CAPTION"
    GLOSSARY_ENTRY = "GLOSSARY_ENTRY"
    TOC_ENTRY = "TOC_ENTRY"
    BIBLIOGRAPHY = "BIBLIOGRAPHY"
    INDEX_ENTRY = "INDEX_ENTRY"
    PAGE_ARTIFACT = "PAGE_ARTIFACT"


# Blocks that carry the book's teaching content (as opposed to navigation or apparatus).
SUBSTANTIVE_BLOCK_KINDS = frozenset(
    {
        BlockKind.PARAGRAPH,
        BlockKind.LIST_ITEM,
        BlockKind.EXERCISE,
        BlockKind.EXAMPLE,
        BlockKind.CAPTION,
        BlockKind.GLOSSARY_ENTRY,
    }
)


class SectionKind(StrEnum):
    CHAPTER = "CHAPTER"
    SECTION = "SECTION"
    FRONT_MATTER = "FRONT_MATTER"
    BACK_MATTER = "BACK_MATTER"
    GLOSSARY = "GLOSSARY"
    SYNTHETIC = "SYNTHETIC"


@dataclass(frozen=True, slots=True)
class ExtractionWarning:
    code: str
    message: str
    pages: tuple[int, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "pages": list(self.pages)}


# ---------------------------------------------------------------- parser output


@dataclass(slots=True, kw_only=True)
class RawBlock:
    """A paragraph-like unit as found in the source, before structural interpretation."""

    text: str
    page_number: int | None = None
    font_size: float | None = None
    bold: bool = False
    italic: bool = False
    # True when the first word is bold, as in a glossary headword followed by a definition.
    starts_bold: bool = False
    # Original-text spans: {"start", "end", "bold", "italic"}. Offsets refer to ``text``.
    emphasis_spans: tuple[dict[str, int | bool], ...] = ()
    # Structural heading level declared by the source (DOCX heading style); None if unknown.
    declared_heading_level: int | None = None
    style_name: str | None = None
    is_list_item: bool = False
    # Vertical position of the block's top/bottom edge relative to page height (PDF only).
    relative_top: float | None = None
    relative_bottom: float | None = None
    line_count: int = 1
    locator: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class OutlineEntry:
    level: int
    title: str
    page_number: int | None


@dataclass(slots=True, kw_only=True)
class ParsedDocument:
    format: DocumentFormat
    page_count: int | None
    blocks: list[RawBlock]
    outline: list[OutlineEntry] = field(default_factory=list)
    title: str | None = None
    pages_with_images: frozenset[int] = frozenset()
    pages_with_text: frozenset[int] = frozenset()
    warnings: list[ExtractionWarning] = field(default_factory=list)
    statistics: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------- normalized output


@dataclass(frozen=True, slots=True)
class Block:
    position: int
    kind: BlockKind
    section_index: int
    original_text: str
    normalized_text: str
    page_number: int | None
    # (normalized_start, original_start, length) runs; see ``normalization.NormalizedText``.
    offset_map: tuple[tuple[int, int, int], ...]
    locator: Mapping[str, Any]
    style: Mapping[str, Any]

    @property
    def is_substantive(self) -> bool:
        return self.kind in SUBSTANTIVE_BLOCK_KINDS

    @property
    def word_count(self) -> int:
        return len(self.normalized_text.split())


@dataclass(frozen=True, slots=True)
class SectionNode:
    index: int
    parent_index: int | None
    heading: str
    number: str
    kind: SectionKind
    depth: int
    start_page: int | None
    end_page: int | None
    word_count: int


@dataclass(frozen=True, slots=True)
class IngestedDocument:
    format: DocumentFormat
    parser_version: str
    title: str | None
    language: str
    page_count: int | None
    sections: tuple[SectionNode, ...]
    blocks: tuple[Block, ...]
    warnings: tuple[ExtractionWarning, ...]
    statistics: Mapping[str, Any]

    @property
    def word_count(self) -> int:
        return sum(block.word_count for block in self.blocks if block.is_substantive)

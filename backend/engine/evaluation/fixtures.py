"""Human-readable synthetic textbooks (TOML) and their conversion to engine inputs.

A fixture file describes a small textbook and, optionally, the findings a human expects:

    title = "Linear algebra primer"
    description = "Eigenvalues are used in chapter 1 but explained in chapter 3."

    [configuration]            # optional AnalysisConfiguration overrides
    assumed_knowledge = ["matrix"]

    [[sections]]
    heading = "Chapter 1 Vectors"
    level = 1
    paragraphs = ["A vector is ...", "..."]

    [[expected_findings]]
    rule = "USE_BEFORE_EXPLANATION"
    concept = "eigenvalue"     # optional; normalized concept name
    section = "1"              # optional; section number or heading

Fixtures are converted to a ``ParsedDocument`` with declared heading levels and then run
through the real structure builder, so structural classification is exercised as well.
"""

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.ingestion import PARSER_VERSION
from engine.ingestion.configuration import IngestionConfiguration
from engine.ingestion.schemas import DocumentFormat, IngestedDocument, ParsedDocument, RawBlock
from engine.ingestion.structure import build_document


@dataclass(frozen=True, slots=True)
class SyntheticSection:
    heading: str
    level: int
    paragraphs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ExpectedFinding:
    rule: str
    concept: str | None = None
    section: str | None = None
    note: str = ""


@dataclass(frozen=True, slots=True)
class SyntheticBook:
    name: str
    title: str
    sections: tuple[SyntheticSection, ...]
    description: str = ""
    configuration: dict[str, Any] = field(default_factory=dict)
    expected_findings: tuple[ExpectedFinding, ...] = ()
    # Rules whose behaviour this fixture is labelled for; unlabelled rules are not scored.
    labelled_rules: tuple[str, ...] = ()


def load_book(path: Path) -> SyntheticBook:
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    try:
        sections = tuple(
            SyntheticSection(
                heading=str(section["heading"]),
                level=int(section.get("level", 1)),
                paragraphs=tuple(str(text) for text in section.get("paragraphs", [])),
            )
            for section in data["sections"]
        )
        expected = tuple(
            ExpectedFinding(
                rule=str(item["rule"]),
                concept=item.get("concept"),
                section=item.get("section"),
                note=str(item.get("note", "")),
            )
            for item in data.get("expected_findings", [])
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid fixture {path.name}: {exc}") from exc
    return SyntheticBook(
        name=path.stem,
        title=str(data.get("title", path.stem)),
        description=str(data.get("description", "")),
        sections=sections,
        configuration=dict(data.get("configuration", {})),
        expected_findings=expected,
        labelled_rules=tuple(data.get("labelled_rules", [])),
    )


def load_books(directory: Path) -> list[SyntheticBook]:
    return [load_book(path) for path in sorted(directory.glob("*.toml"))]


_EMPHASIS = re.compile(r"\*\*(.+?)\*\*|\*(.+?)\*")


def strip_emphasis(text: str) -> tuple[str, tuple[dict[str, int | bool], ...]]:
    """Turn ``**bold**`` and ``*italic*`` markers into plain text plus emphasis spans."""
    parts: list[str] = []
    spans: list[dict[str, int | bool]] = []
    cursor = 0
    for match in _EMPHASIS.finditer(text):
        parts.append(text[cursor : match.start()])
        bold = match.group(1) is not None
        content = match.group(1) if bold else match.group(2) or ""
        start = sum(len(part) for part in parts)
        parts.append(content)
        spans.append(
            {"start": start, "end": start + len(content), "bold": bold, "italic": not bold}
        )
        cursor = match.end()
    parts.append(text[cursor:])
    return "".join(parts), tuple(spans)


def to_parsed_document(book: SyntheticBook) -> ParsedDocument:
    blocks: list[RawBlock] = []
    for section in book.sections:
        blocks.append(
            RawBlock(text=section.heading, declared_heading_level=section.level, bold=True)
        )
        for paragraph in section.paragraphs:
            text, spans = strip_emphasis(paragraph)
            blocks.append(RawBlock(text=text, emphasis_spans=spans, starts_bold=bool(spans)))
    return ParsedDocument(
        format=DocumentFormat.DOCX,
        page_count=None,
        blocks=blocks,
        title=book.title,
        statistics={"synthetic_fixture": book.name},
    )


def to_ingested_document(
    book: SyntheticBook, config: IngestionConfiguration | None = None
) -> IngestedDocument:
    return build_document(
        to_parsed_document(book), config or IngestionConfiguration(), PARSER_VERSION
    )

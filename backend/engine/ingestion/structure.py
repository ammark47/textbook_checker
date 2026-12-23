"""Reconstruct document structure from parser output.

Signals, strongest first:
1. Declared structure: DOCX heading styles/outline levels, PDF outline (bookmarks).
2. Textual numbering: "Chapter 3", "3.2 Title", "Appendix A".
3. Typography: font size relative to body text (rank determines level).

Navigation/apparatus content is classified so that analysis can ignore or treat it specially:
running headers/footers and page numbers (PAGE_ARTIFACT), tables of contents (TOC_ENTRY),
bibliographies, indexes, glossaries (kept for concept extraction), exercises, examples, captions.

When no headings can be identified the document is split into synthetic sections so that
section-level analysis remains possible; this is reported as an extraction warning.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from engine.ingestion.configuration import IngestionConfiguration
from engine.ingestion.index import IndexEntry, is_index_continuation, parse_index_line
from engine.ingestion.normalization import NormalizedText, normalize
from engine.ingestion.schemas import (
    Block,
    BlockKind,
    ExtractionWarning,
    IngestedDocument,
    ParsedDocument,
    RawBlock,
    SectionKind,
    SectionNode,
)

_CHAPTER = re.compile(
    r"^(chapter|unit|part|lesson|module)\s+(\d+|[ivxlcdm]+|[a-z])\b[\s:.\-]*(.*)$", re.I
)
_APPENDIX = re.compile(r"^appendix\s+([a-z]|\d+)\b[\s:.\-]*(.*)$", re.I)
_NUMBERED = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){0,4})\.?\s+([^\d\s].*)$")
_SECTION_WORD = re.compile(r"^(?:section|§)\s*(\d+(?:\.\d+)*)\s*[:.\-]?\s*(.*)$", re.I)

_TOC_HEADING = re.compile(r"^(table of )?contents$", re.I)
_TOC_DOT_LEADER = re.compile(r"^.{2,}?(?:\s*\.(?:\s?\.){2,})\s*\d{1,4}$")
_TOC_LINE = re.compile(r"^.{2,}?\s(\d{1,4}|[ivxlc]{1,6})$", re.I)

_EXERCISE_START = re.compile(
    r"^(?:(?:exercise|problem|question)\s*\d+(?:\.\d+)*\b|q\d+[.):])", re.I
)
_EXAMPLE_START = re.compile(r"^example\s*(?:\d+(?:\.\d+)*\b|[:.\-])", re.I)
_CAPTION_START = re.compile(
    r"^(?:figure|fig\.|table|diagram|illustration|exhibit)\s*\d+(?:\.\d+)*[a-z]?\b", re.I
)

_GLOSSARY_COLON = re.compile(r"^.{1,80}?(?::\s*|\s[-\u2013\u2014]\s)\S")
_NUMBERED_CHAPTER = re.compile(r"^\d{1,2}\s+[A-Za-z]")

_SPECIAL_HEADINGS: dict[str, str] = {
    "glossary": "glossary",
    "glossary of terms": "glossary",
    "key terms": "glossary",
    "key terms and definitions": "glossary",
    "references": "bibliography",
    "bibliography": "bibliography",
    "works cited": "bibliography",
    "further reading": "bibliography",
    "index": "index",
    "subject index": "index",
    "preface": "front",
    "foreword": "front",
    "acknowledgements": "front",
    "acknowledgments": "front",
    "about the author": "front",
    "about the authors": "front",
    "dedication": "front",
    "how to use this book": "front",
    "answers to selected exercises": "back",
    "answer key": "back",
    "answers": "back",
    "solutions": "back",
}
_CALLOUT_HEADINGS = frozenset(
    {
        "bring it home",
        "clear it up",
        "link it up",
        "work it out",
        "learning objectives",
    }
)
_BACK_MATTER_CONTEXTS = frozenset({"back", "index", "bibliography"})
_RUNNING_HEADER = re.compile(
    r"^(?:\d{1,4}\s+).+"
    r"|.+\s+\d{1,4}$",
    re.I,
)
_TRAILING_PAGE = re.compile(r"\s+\d{1,4}$")
_TOC_NUMBERS = re.compile(r"\b\d+(?:\.\d+)*\b")
_GLUED_NUMBER = re.compile(r"^(\d+(?:\.\d+)*)([^\W\d_])")
_CHAPTER_GLUED = re.compile(r"^(chapter|appendix|unit|part|section)(\d+)\b", re.I)
_DUP_CHAPTER_PREFIX = re.compile(r"^(\d+)\s+\1(?:\s*[•·.\-]+)?\s*")
_SINGLE_LETTER = re.compile(r"^[A-Za-z]$")
_CHAPTER_NUMBER = re.compile(r"^\d{1,2}$")
_FRONT_MATTER_OPENERS = frozenset(
    {"preface", "about the authors", "about the author", "answer key"}
)
_EXERCISE_HEADING = re.compile(
    r"^(exercises|problems|practice problems|review questions|questions|check your "
    r"understanding|self[- ]test)\b",
    re.I,
)
_PAGE_NUMBER = re.compile(r"^(?:page\s*)?(?:#|[ivxlc]{1,6})(?:\s*(?:of|/)\s*#)?$|^-\s*#\s*-$", re.I)
_ENGLISH_STOPWORDS = frozenset(
    [
        "the",
        "of",
        "and",
        "to",
        "in",
        "is",
        "that",
        "for",
        "it",
        "as",
        "was",
        "with",
        "be",
        "by",
        "on",
        "not",
        "this",
        "are",
        "or",
        "from",
        "at",
        "which",
        "an",
        "we",
        "can",
        "these",
        "each",
        "have",
        "has",
        "their",
        "its",
        "also",
    ]
)


@dataclass(slots=True)
class _Prepared:
    raw: RawBlock
    normalized: NormalizedText
    kind: BlockKind | None = None
    heading_level: int | None = None
    section_number: str = ""


@dataclass(slots=True)
class _SectionDraft:
    heading: str
    number: str
    kind: SectionKind
    depth: int
    parent: int | None
    context: str | None
    blocks: list[int] = field(default_factory=list)


def _starts_glossary_entry(block: _Prepared) -> bool:
    if block.raw.starts_bold:
        return True
    flags = block.raw.locator.get("starts_bold_lines")
    if isinstance(flags, list) and flags and flags[0]:
        return True
    return _GLOSSARY_COLON.match(block.normalized.text) is not None


def _is_glossary_continuation(block: _Prepared) -> bool:
    """PDF wrap lines lack a bold headword; DOCX/colon entries are already separate blocks."""
    flags = block.raw.locator.get("starts_bold_lines")
    return isinstance(flags, list) and not _starts_glossary_entry(block)


def _line_offsets(text: str) -> list[tuple[int, int]]:
    offsets: list[tuple[int, int]] = []
    start = 0
    for line in text.splitlines():
        offsets.append((start, start + len(line)))
        start += len(line) + 1
    return offsets


def _slice_emphasis(
    spans: tuple[dict[str, int | bool], ...], start: int, end: int
) -> tuple[dict[str, int | bool], ...]:
    sliced: list[dict[str, int | bool]] = []
    for span in spans:
        span_start = int(span["start"])
        span_end = int(span["end"])
        left = max(span_start, start)
        right = min(span_end, end)
        if right > left:
            sliced.append(
                {
                    "start": left - start,
                    "end": right - start,
                    "bold": bool(span["bold"]),
                    "italic": bool(span["italic"]),
                }
            )
    return tuple(sliced)


def _prepared_from_lines(
    source: _Prepared,
    lines: list[str],
    flags: list[bool] | None,
    *,
    line_indexes: list[int] | None = None,
) -> _Prepared:
    text = "\n".join(lines)
    locator = dict(source.raw.locator)
    if flags is not None:
        locator["starts_bold_lines"] = flags
    source_lines = source.raw.text.splitlines()
    offsets = _line_offsets(source.raw.text)
    indexes = line_indexes if line_indexes is not None else list(range(len(lines)))
    spans: list[dict[str, int | bool]] = []
    cursor = 0
    x0s = locator.get("line_x0s")
    kept_x0: list[float] = []
    for position, line_index in enumerate(indexes):
        if position:
            cursor += 1
        if 0 <= line_index < len(offsets):
            line_start, line_end = offsets[line_index]
            for span in _slice_emphasis(source.raw.emphasis_spans, line_start, line_end):
                spans.append(
                    {
                        "start": int(span["start"]) + cursor,
                        "end": int(span["end"]) + cursor,
                        "bold": bool(span["bold"]),
                        "italic": bool(span["italic"]),
                    }
                )
            if isinstance(x0s, list) and line_index < len(x0s):
                kept_x0.append(float(x0s[line_index]))
        cursor += (
            len(source_lines[line_index])
            if 0 <= line_index < len(source_lines)
            else len(lines[position])
        )
    if kept_x0:
        locator["line_x0s"] = kept_x0
    raw = replace(
        source.raw,
        text=text,
        starts_bold=bool(flags[0]) if flags else source.raw.starts_bold,
        emphasis_spans=tuple(spans),
        line_count=len(lines),
        locator=locator,
    )
    return _Prepared(
        raw=raw,
        normalized=normalize(text),
        kind=source.kind,
        heading_level=source.heading_level,
        section_number=source.section_number,
    )


def _split_glossary_block(block: _Prepared) -> list[_Prepared]:
    """Split a concatenated glossary paragraph on lines that begin with a bold headword."""
    flags = block.raw.locator.get("starts_bold_lines")
    lines = block.raw.text.splitlines()
    if (
        not isinstance(flags, list)
        or len(flags) != len(lines)
        or sum(1 for flag in flags if flag) <= 1
    ):
        return [block]
    groups: list[tuple[list[str], list[bool]]] = []
    for line, starts in zip(lines, flags, strict=True):
        if starts or not groups:
            groups.append(([line], [bool(starts)]))
        else:
            groups[-1][0].append(line)
            groups[-1][1].append(bool(starts))
    prepared: list[_Prepared] = []
    cursor = 0
    for group_lines, group_flags in groups:
        indexes = list(range(cursor, cursor + len(group_lines)))
        prepared.append(_prepared_from_lines(block, group_lines, group_flags, line_indexes=indexes))
        cursor += len(group_lines)
    return prepared


def _split_index_block(block: _Prepared) -> list[_Prepared]:
    """Emit one prepared block per index line so entries stay independently parsed."""
    lines = [line for line in block.raw.text.splitlines() if line.strip()]
    if len(lines) <= 1:
        return [block]
    raw_lines = block.raw.text.splitlines()
    pieces: list[_Prepared] = []
    for index, line in enumerate(raw_lines):
        if not line.strip():
            continue
        flags = block.raw.locator.get("starts_bold_lines")
        line_flags = (
            [bool(flags[index])] if isinstance(flags, list) and index < len(flags) else None
        )
        pieces.append(_prepared_from_lines(block, [line], line_flags, line_indexes=[index]))
    return pieces or [block]


def _index_indent(block: _Prepared, baseline: float | None) -> bool:
    x0s = block.raw.locator.get("line_x0s")
    if not isinstance(x0s, list) or not x0s or baseline is None:
        return block.normalized.text[:1].isspace() or block.raw.text.startswith(("  ", "\t"))
    return float(x0s[0]) > baseline + 8.0


def _annotate_index_entry(block: _Prepared, entry: IndexEntry, indent: float | None) -> None:
    locator = dict(block.raw.locator)
    locator["index_term"] = entry.term
    locator["index_pages"] = list(entry.pages)
    locator["index_subterm"] = entry.subterm
    if entry.see:
        locator["index_see"] = entry.see
    if indent is not None:
        locator["index_indent"] = indent
    block.raw = replace(block.raw, locator=locator)


def _normalized_emphasis(prepared: _Prepared) -> list[dict[str, int | bool]]:
    mapped: list[dict[str, int | bool]] = []
    for span in prepared.raw.emphasis_spans:
        normalized = prepared.normalized.normalized_span(int(span["start"]), int(span["end"]))
        if normalized is None:
            continue
        start, end = normalized
        if end > start:
            mapped.append(
                {
                    "start": start,
                    "end": end,
                    "bold": bool(span["bold"]),
                    "italic": bool(span["italic"]),
                }
            )
    return mapped


def _merge_prepared(left: _Prepared, right: _Prepared) -> _Prepared:
    left_flags = left.raw.locator.get("starts_bold_lines")
    right_flags = right.raw.locator.get("starts_bold_lines")
    flags: list[bool] | None = None
    if isinstance(left_flags, list) and isinstance(right_flags, list):
        flags = [bool(flag) for flag in left_flags] + [bool(flag) for flag in right_flags]
    merged_text = "\n".join([*left.raw.text.splitlines(), *right.raw.text.splitlines()])
    spans = [
        *left.raw.emphasis_spans,
        *[
            {
                "start": int(span["start"]) + len(left.raw.text) + 1,
                "end": int(span["end"]) + len(left.raw.text) + 1,
                "bold": bool(span["bold"]),
                "italic": bool(span["italic"]),
            }
            for span in right.raw.emphasis_spans
        ],
    ]
    locator = dict(left.raw.locator)
    if flags is not None:
        locator["starts_bold_lines"] = flags
    left_x0 = left.raw.locator.get("line_x0s")
    right_x0 = right.raw.locator.get("line_x0s")
    if isinstance(left_x0, list) and isinstance(right_x0, list):
        locator["line_x0s"] = [*left_x0, *right_x0]
    raw = replace(
        left.raw,
        text=merged_text,
        emphasis_spans=tuple(spans),
        line_count=merged_text.count("\n") + 1,
        locator=locator,
        starts_bold=left.raw.starts_bold,
    )
    return _Prepared(
        raw=raw,
        normalized=normalize(merged_text),
        kind=left.kind,
        heading_level=left.heading_level,
        section_number=left.section_number,
    )


def _mark_leading_front_matter(drafts: list[_SectionDraft]) -> None:
    """Treat titled sections before the first chapter as front matter."""
    first_chapter = next(
        (
            index
            for index, draft in enumerate(drafts)
            if _CHAPTER.match(repair_heading(draft.heading))
            or _NUMBERED_CHAPTER.match(repair_heading(draft.heading))
        ),
        None,
    )
    if first_chapter is None:
        return
    reserved = {SectionKind.FRONT_MATTER, SectionKind.GLOSSARY, SectionKind.BACK_MATTER}
    for draft in drafts[:first_chapter]:
        if draft.kind in reserved or draft.context in {"toc", "glossary", "bibliography", "index"}:
            continue
        draft.kind = SectionKind.FRONT_MATTER
        draft.context = draft.context or "front"


def repair_heading(text: str) -> str:
    """Normalize a heading extracted from a PDF: spacing, page numbers, duplicated prefixes."""
    text = " ".join(text.split())
    text = _CHAPTER_GLUED.sub(r"\1 \2", text)
    text = _GLUED_NUMBER.sub(r"\1 \2", text)
    text = _TRAILING_PAGE.sub("", text).strip()
    text = _DUP_CHAPTER_PREFIX.sub("", text).strip(" •·.-")
    return text


def _heading_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", repair_heading(text).lower()).strip()


def _without_numbering(text: str) -> str:
    text = repair_heading(text)
    for pattern in (_CHAPTER, _APPENDIX, _SECTION_WORD, _NUMBERED):
        match = pattern.match(text)
        if match:
            captured = match.group(match.lastindex or 1).strip()
            return captured or text
    return text


def _section_number(text: str) -> str:
    text = repair_heading(text)
    if match := _CHAPTER.match(text):
        return match.group(2)
    if match := _APPENDIX.match(text):
        return match.group(1).upper()
    if match := _SECTION_WORD.match(text):
        return match.group(1)
    if match := _NUMBERED.match(text):
        return match.group(1)
    return ""


def _body_font_size(blocks: list[_Prepared]) -> float | None:
    weights: Counter[float] = Counter()
    for block in blocks:
        if block.raw.font_size and block.kind is None:
            weights[round(block.raw.font_size * 2) / 2] += len(block.normalized.text)
    return weights.most_common(1)[0][0] if weights else None


def _signature(text: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", text.lower())).strip()


class _StructureBuilder:
    def __init__(self, parsed: ParsedDocument, config: IngestionConfiguration) -> None:
        self.parsed = parsed
        self.config = config
        self.warnings: list[ExtractionWarning] = list(parsed.warnings)
        self.blocks = [
            _Prepared(raw=raw, normalized=normalize(raw.text))
            for raw in parsed.blocks
            if raw.text.strip()
        ]
        self.blocks = [block for block in self.blocks if block.normalized.text]
        self.statistics: dict[str, int] = defaultdict(int)

    # ------------------------------------------------------------ page artifacts
    def mark_page_artifacts(self, body_size: float | None) -> None:
        band = self.config.page_band_fraction
        candidates: dict[str, set[int]] = defaultdict(set)
        in_band: list[_Prepared] = []
        for block in self.blocks:
            raw = block.raw
            if raw.relative_top is None or raw.relative_bottom is None or raw.page_number is None:
                continue
            if not (raw.relative_top <= band or raw.relative_bottom >= 1 - band):
                continue
            if raw.line_count > 2 or len(block.normalized.text.split()) > 15:
                continue
            if body_size and raw.font_size and raw.font_size > body_size * 1.05:
                continue
            in_band.append(block)
            candidates[_signature(block.normalized.text)].add(raw.page_number)

        # Chapter running headers repeat inside one chapter, not across a quarter of the book.
        threshold = self.config.artifact_min_pages
        for block in in_band:
            signature = _signature(block.normalized.text)
            pages = candidates[signature]
            consecutive = any(page + 1 in pages for page in pages)
            patterned = bool(_RUNNING_HEADER.match(block.normalized.text.strip()))
            if (
                _PAGE_NUMBER.match(signature)
                or len(pages) >= threshold
                or (consecutive and len(pages) >= 2)
                or patterned
            ):
                block.kind = BlockKind.PAGE_ARTIFACT
                self.statistics["page_artifacts"] += 1

    # ------------------------------------------------------------ table of contents
    @staticmethod
    def _toc_line_ratio(block: _Prepared, pattern: re.Pattern[str]) -> float:
        lines = [line.strip() for line in block.raw.text.splitlines() if line.strip()]
        if not lines:
            return 0.0
        return sum(1 for line in lines if pattern.match(line)) / len(lines)

    def _is_toc_style(self, block: _Prepared) -> bool:
        style = (block.raw.style_name or "").lower()
        return style.startswith("toc") or style == "table of contents"

    def _looks_like_dotted_toc(self, block: _Prepared) -> bool:
        return self._toc_line_ratio(block, _TOC_DOT_LEADER) >= 0.6

    # ------------------------------------------------------------ headings
    def _outline_levels(self) -> dict[str, list[tuple[int, int | None]]]:
        levels: dict[str, list[tuple[int, int | None]]] = defaultdict(list)
        for entry in self.parsed.outline:
            levels[_heading_key(entry.title)].append((entry.level, entry.page_number))
        return levels

    def _heading_signal(
        self,
        block: _Prepared,
        body_size: float | None,
        outline: dict[str, list[tuple[int, int | None]]],
    ) -> tuple[str, float] | None:
        """Classify a block as a heading candidate; returns (signal, level_or_font_size)."""
        text = repair_heading(block.normalized.text)
        raw = block.raw
        words = text.split()
        if not words or len(words) > self.config.heading_max_words or raw.line_count > 3:
            return None
        if _SINGLE_LETTER.match(text):
            return None
        if _heading_key(text) in _CALLOUT_HEADINGS:
            return None
        if raw.is_list_item and raw.declared_heading_level is None:
            return None
        if raw.declared_heading_level is not None:
            return "declared", float(raw.declared_heading_level)

        key = _heading_key(text)
        for level, page in outline.get(key, []):
            if page is None or raw.page_number is None or abs(page - raw.page_number) <= 1:
                return "declared", float(level)

        larger = bool(body_size and raw.font_size and raw.font_size >= body_size * 1.05)
        emphasized = larger or raw.bold
        ends_sentence = text.endswith((".", "?", "!", ";", ","))
        if _CHAPTER.match(text) and (emphasized or len(words) <= 8) and not ends_sentence:
            return "chapter", 1.0
        if (
            _CHAPTER_NUMBER.match(text)
            and raw.font_size
            and raw.font_size >= 24
            and (emphasized or (body_size and raw.font_size >= body_size * 2))
        ):
            return "chapter", 1.0
        if _APPENDIX.match(text) and emphasized and not ends_sentence:
            return "chapter", 1.0
        numbered = _NUMBERED.match(text) or _SECTION_WORD.match(text)
        if numbered and emphasized and not ends_sentence:
            return "numbered", float(numbered.group(1).count(".") + 1)
        special = _heading_key(_without_numbering(text))
        if (
            not ends_sentence
            and (
                special in _SPECIAL_HEADINGS
                or _EXERCISE_HEADING.match(special)
                or _TOC_HEADING.match(special)
            )
            and (emphasized or special in _SPECIAL_HEADINGS or _TOC_HEADING.match(special))
        ):
            return "special", 0.0
        if (
            body_size
            and raw.font_size
            and raw.font_size >= body_size * self.config.heading_font_ratio
            and not ends_sentence
        ):
            return "font", raw.font_size
        return None

    def _toc_continues(self, block: _Prepared) -> bool:
        """Keep consuming TOC lines until a real body or front-matter opener."""
        raw = block.raw
        repaired = repair_heading(block.normalized.text)
        font = raw.font_size or 0.0
        declared = raw.declared_heading_level is not None
        # Outline matches also hit TOC titles; only treat a declared heading as the
        # end of the TOC when it has body-chapter typography or no font information.
        chapter_opener = bool(
            (declared and (raw.font_size is None or font >= 18))
            or (font >= 20 and (_CHAPTER.match(repaired) or _CHAPTER_NUMBER.match(repaired)))
        )
        special = _heading_key(_without_numbering(repaired))
        front_opener = special in _FRONT_MATTER_OPENERS and font >= 14
        # Chapter titles in the TOC may end with "!" ("Welcome to Economics!").
        words = repaired.split()
        sentence_prose = len(words) > 20 and repaired.endswith((".", "?", "!"))
        prose = len(words) > 20 or (len(words) > 12 and repaired.endswith((".", "?")))
        # Body sentences often contain several numbers. Only short locator lines stay in the TOC.
        toc_like = not sentence_prose and (
            bool(_TRAILING_PAGE.search(block.normalized.text.strip()))
            or len(_TOC_NUMBERS.findall(block.normalized.text)) >= 2
        )
        ends_toc = (chapter_opener or front_opener or prose or sentence_prose) and not toc_like
        return not ends_toc

    def assign_heading_levels(self, body_size: float | None) -> None:
        outline = self._outline_levels()
        signals: list[tuple[_Prepared, str, float]] = []
        in_toc = False
        for block in self.blocks:
            if block.kind == BlockKind.PAGE_ARTIFACT:
                continue
            if self._is_toc_style(block) or self._looks_like_dotted_toc(block):
                block.kind = BlockKind.TOC_ENTRY
                continue
            if in_toc:
                if self._toc_continues(block):
                    block.kind = BlockKind.TOC_ENTRY
                    continue
                in_toc = False
            signal = self._heading_signal(block, body_size, outline)
            if signal is None:
                continue
            signals.append((block, *signal))
            if _TOC_HEADING.match(_heading_key(block.normalized.text)):
                in_toc = True

        has_chapters = any(kind == "chapter" for _, kind, _ in signals)
        chapter_sizes = [
            block.raw.font_size
            for block, kind, _ in signals
            if kind == "chapter" and block.raw.font_size
        ]
        font_sizes = sorted({value for _, kind, value in signals if kind == "font"}, reverse=True)
        deepest = self.config.max_heading_levels
        for block, kind, value in signals:
            match kind:
                case "declared" | "chapter":
                    level = int(value)
                case "numbered":
                    # Level follows the numbering depth ("3.2" -> 2); under explicit chapters
                    # numbered headings are never top-level.
                    level = max(int(value), 2) if has_chapters else int(value)
                case "special":
                    level = (
                        2
                        if has_chapters
                        and _EXERCISE_HEADING.match(
                            _heading_key(_without_numbering(block.normalized.text))
                        )
                        else 1
                    )
                case _:
                    level = font_sizes.index(value) + 1
                    if chapter_sizes and value < min(chapter_sizes):
                        level = max(level, 2)
            block.kind = BlockKind.HEADING
            block.heading_level = max(1, min(level, deepest))
            repaired = repair_heading(block.normalized.text)
            block.normalized = NormalizedText(
                text=repaired or block.normalized.text,
                segments=block.normalized.segments,
            )
            block.section_number = _section_number(block.normalized.text)
        self._attach_chapter_titles()
        self.statistics["headings"] = sum(
            1 for block in self.blocks if block.kind == BlockKind.HEADING
        )

    def _is_chapter_title_fragment(self, block: _Prepared, page: int | None) -> bool:
        if block.kind == BlockKind.PAGE_ARTIFACT or block.raw.page_number != page:
            return False
        title = repair_heading(block.normalized.text)
        font = block.raw.font_size or 0.0
        return bool(title) and font >= 16 and len(title.split()) <= self.config.heading_max_words

    def _demote_heading(self, block: _Prepared) -> None:
        if block.kind == BlockKind.HEADING:
            block.kind = None
            block.heading_level = None

    def _attach_chapter_titles(self) -> None:
        """OpenStax chapter openers are a giant number beside a wrapped chapter title."""
        for index, block in enumerate(self.blocks):
            if block.kind != BlockKind.HEADING or not _CHAPTER_NUMBER.match(block.normalized.text):
                continue
            page = block.raw.page_number
            parts: list[str] = []
            previous = index - 1
            while previous >= 0 and self.blocks[previous].kind == BlockKind.PAGE_ARTIFACT:
                previous -= 1
            if previous >= 0 and self._is_chapter_title_fragment(self.blocks[previous], page):
                parts.append(repair_heading(self.blocks[previous].normalized.text))
                self._demote_heading(self.blocks[previous])
            for follower in self.blocks[index + 1 :]:
                if follower.kind == BlockKind.PAGE_ARTIFACT:
                    continue
                if not self._is_chapter_title_fragment(follower, page):
                    break
                parts.append(repair_heading(follower.normalized.text))
                self._demote_heading(follower)
            if parts:
                block.normalized = NormalizedText(
                    text=f"{block.normalized.text} {' '.join(parts)}",
                    segments=block.normalized.segments,
                )

    # ------------------------------------------------------------ section tree
    def _special_kind(self, heading: str) -> tuple[SectionKind | None, str | None]:
        key = _heading_key(_without_numbering(heading))
        if _TOC_HEADING.match(key):
            return SectionKind.FRONT_MATTER, "toc"
        special = _SPECIAL_HEADINGS.get(key)
        if special == "glossary":
            return SectionKind.GLOSSARY, "glossary"
        if special in {"bibliography", "index", "back"}:
            return SectionKind.BACK_MATTER, "back" if special == "back" else special
        if special == "front":
            return SectionKind.FRONT_MATTER, "front"
        if _EXERCISE_HEADING.match(key):
            return None, "exercises"
        return None, None

    def build_sections(self) -> list[_SectionDraft]:
        sections: list[_SectionDraft] = []
        stack: list[int] = []
        # Page artifacts (running headers) before the first heading must not create a
        # front-matter section on their own; they join whichever section comes first.
        pending: list[int] = []
        for index, block in enumerate(self.blocks):
            if not sections and block.kind == BlockKind.PAGE_ARTIFACT:
                pending.append(index)
                continue
            if block.kind == BlockKind.HEADING and block.heading_level is not None:
                inherited_back = bool(stack) and sections[stack[-1]].kind == SectionKind.BACK_MATTER
                special_kind, context = self._special_kind(block.normalized.text)
                inherited: str | None = None
                parent: int | None
                if inherited_back and special_kind is None:
                    # Answer-key "Chapter N" lines must not reopen teaching chapters.
                    parent = stack[-1]
                    depth = sections[parent].depth + 1
                    kind = SectionKind.BACK_MATTER
                    context = sections[parent].context or "back"
                else:
                    target_depth = block.heading_level - 1
                    while stack and sections[stack[-1]].depth >= target_depth:
                        stack.pop()
                    parent = stack[-1] if stack else None
                    depth = sections[parent].depth + 1 if parent is not None else 0
                    inherited = sections[parent].context if parent is not None else None
                    kind = special_kind or (
                        SectionKind.CHAPTER if depth == 0 else SectionKind.SECTION
                    )
                    if special_kind is None and parent is not None:
                        parent_kind = sections[parent].kind
                        if parent_kind in {
                            SectionKind.GLOSSARY,
                            SectionKind.BACK_MATTER,
                            SectionKind.FRONT_MATTER,
                        }:
                            kind = parent_kind
                    context = context or inherited
                sections.append(
                    _SectionDraft(
                        heading=block.normalized.text[:500],
                        number=block.section_number[:32],
                        kind=kind,
                        depth=depth,
                        parent=parent,
                        context=context or inherited,
                    )
                )
                stack.append(len(sections) - 1)
            elif not sections:
                sections.append(
                    _SectionDraft(
                        heading="Front matter",
                        number="",
                        kind=SectionKind.FRONT_MATTER,
                        depth=0,
                        parent=None,
                        context=None,
                    )
                )
                stack.append(0)
            if pending:
                sections[stack[-1]].blocks.extend(pending)
                pending.clear()
            sections[stack[-1]].blocks.append(index)
        if pending:
            sections.append(
                _SectionDraft(
                    heading="Front matter",
                    number="",
                    kind=SectionKind.FRONT_MATTER,
                    depth=0,
                    parent=None,
                    context=None,
                    blocks=pending,
                )
            )
        return sections

    def synthetic_sections(self) -> list[_SectionDraft]:
        sections: list[_SectionDraft] = []
        words = 0
        for index, block in enumerate(self.blocks):
            if not sections or words >= self.config.synthetic_section_words:
                sections.append(
                    _SectionDraft(
                        heading=f"Part {len(sections) + 1}",
                        number="",
                        kind=SectionKind.SYNTHETIC,
                        depth=0,
                        parent=None,
                        context=None,
                    )
                )
                words = 0
            sections[-1].blocks.append(index)
            if block.kind is None:
                words += len(block.normalized.text.split())
        return sections

    # ------------------------------------------------------------ block kinds
    def classify_block(self, block: _Prepared, context: str | None) -> BlockKind:
        if block.kind is not None:
            return block.kind
        text = block.normalized.text
        style = (block.raw.style_name or "").lower()
        match context:
            case "toc":
                return BlockKind.TOC_ENTRY
            case "glossary":
                return BlockKind.GLOSSARY_ENTRY
            case "bibliography":
                return BlockKind.BIBLIOGRAPHY
            case "index":
                return BlockKind.INDEX_ENTRY
        if style == "caption" or (_CAPTION_START.match(text) and len(text.split()) <= 60):
            return BlockKind.CAPTION
        if _EXAMPLE_START.match(text):
            return BlockKind.EXAMPLE
        if context == "exercises" or _EXERCISE_START.match(text):
            return BlockKind.EXERCISE
        if block.raw.is_list_item:
            return BlockKind.LIST_ITEM
        return BlockKind.PARAGRAPH

    # ------------------------------------------------------------ assembly
    def build(self, parser_version: str) -> IngestedDocument:
        body_size = _body_font_size(self.blocks)
        if self.parsed.page_count and self.parsed.page_count >= self.config.artifact_min_pages:
            self.mark_page_artifacts(body_size)
        self.assign_heading_levels(body_size)

        has_headings = any(block.kind == BlockKind.HEADING for block in self.blocks)
        if has_headings:
            drafts = self.build_sections()
            _mark_leading_front_matter(drafts)
        else:
            drafts = self.synthetic_sections()
            self.warnings.append(
                ExtractionWarning(
                    code="NO_STRUCTURE_DETECTED",
                    message=(
                        "No chapter or section headings could be identified; the document was "
                        "split into synthetic sections of similar length."
                    ),
                )
            )
        if self.parsed.outline and self.statistics["headings"] < len(self.parsed.outline) / 2:
            self.warnings.append(
                ExtractionWarning(
                    code="OUTLINE_PARTIALLY_MATCHED",
                    message="Fewer than half of the PDF outline entries were found in the text.",
                )
            )

        blocks: list[Block] = []
        section_pages: list[list[int]] = [[] for _ in drafts]
        section_words = [0] * len(drafts)

        def emit(prepared: _Prepared, kind: BlockKind, section_index: int) -> None:
            raw = prepared.raw
            block = Block(
                position=len(blocks),
                kind=kind,
                section_index=section_index,
                original_text=raw.text,
                normalized_text=prepared.normalized.text,
                page_number=raw.page_number,
                offset_map=prepared.normalized.segments,
                locator=dict(raw.locator),
                style={
                    key: value
                    for key, value in {
                        "font_size": raw.font_size,
                        "bold": raw.bold or None,
                        "italic": raw.italic or None,
                        "style_name": raw.style_name,
                        "heading_level": prepared.heading_level,
                        "emphasis": _normalized_emphasis(prepared) or None,
                    }.items()
                    if value is not None
                },
            )
            blocks.append(block)
            if raw.page_number is not None:
                section_pages[section_index].append(raw.page_number)
            if block.is_substantive:
                section_words[section_index] += block.word_count
            self.statistics[f"blocks_{kind.value.lower()}"] += 1

        for section_index, draft in enumerate(drafts):
            open_glossary: _Prepared | None = None
            for block_index in draft.blocks:
                prepared = self.blocks[block_index]
                kind = self.classify_block(prepared, draft.context)
                if kind == BlockKind.GLOSSARY_ENTRY:
                    for piece in _split_glossary_block(prepared):
                        if open_glossary is not None and _is_glossary_continuation(piece):
                            open_glossary = _merge_prepared(open_glossary, piece)
                        else:
                            if open_glossary is not None:
                                emit(open_glossary, BlockKind.GLOSSARY_ENTRY, section_index)
                            open_glossary = piece
                    continue
                if open_glossary is not None:
                    emit(open_glossary, BlockKind.GLOSSARY_ENTRY, section_index)
                    open_glossary = None
                if kind == BlockKind.INDEX_ENTRY:
                    _emit_index_block(prepared, section_index, emit)
                    continue
                emit(prepared, kind, section_index)
            if open_glossary is not None:
                emit(open_glossary, BlockKind.GLOSSARY_ENTRY, section_index)

        _link_index_locators(blocks)

        # A section's page range covers its descendants.
        for index in range(len(drafts) - 1, -1, -1):
            parent = drafts[index].parent
            if parent is not None:
                section_pages[parent].extend(section_pages[index])

        sections = tuple(
            SectionNode(
                index=index,
                parent_index=draft.parent,
                heading=draft.heading,
                number=draft.number,
                kind=draft.kind,
                depth=draft.depth,
                start_page=min(section_pages[index]) if section_pages[index] else None,
                end_page=max(section_pages[index]) if section_pages[index] else None,
                word_count=section_words[index],
            )
            for index, draft in enumerate(drafts)
        )
        return IngestedDocument(
            format=self.parsed.format,
            parser_version=parser_version,
            title=self.parsed.title,
            language=detect_language(blocks),
            page_count=self.parsed.page_count,
            sections=sections,
            blocks=tuple(blocks),
            warnings=tuple(self.warnings),
            statistics={**self.parsed.statistics, **self.statistics},
        )


def _emit_index_block(
    prepared: _Prepared,
    section_index: int,
    emit: Callable[[_Prepared, BlockKind, int], None],
) -> None:
    """Split, parse, and emit index lines, joining wrapped locator continuations."""
    baseline = None
    open_index: _Prepared | None = None
    for piece in _split_index_block(prepared):
        x0s = piece.raw.locator.get("line_x0s")
        indent = float(x0s[0]) if isinstance(x0s, list) and x0s else None
        if baseline is None and indent is not None:
            baseline = indent
        if open_index is not None and is_index_continuation(piece.raw.text):
            open_index = _merge_prepared(open_index, piece)
            entry = parse_index_line(
                open_index.normalized.text,
                indented=_index_indent(open_index, baseline),
            )
            if entry is not None:
                _annotate_index_entry(open_index, entry, indent)
            continue
        if open_index is not None:
            emit(open_index, BlockKind.INDEX_ENTRY, section_index)
        open_index = piece
        entry = parse_index_line(piece.normalized.text, indented=_index_indent(piece, baseline))
        if entry is not None:
            _annotate_index_entry(piece, entry, indent)
    if open_index is not None:
        emit(open_index, BlockKind.INDEX_ENTRY, section_index)


def _link_index_locators(blocks: list[Block]) -> None:
    """Map index page locators onto sections; disambiguate a shared page by searching the term."""
    pages_to_sections: dict[int, list[int]] = defaultdict(list)
    section_count = max((block.section_index for block in blocks), default=-1) + 1
    section_pages: list[set[int]] = [set() for _ in range(section_count)]
    for block in blocks:
        if block.page_number is not None:
            section_pages[block.section_index].add(block.page_number)
    for index, pages in enumerate(section_pages):
        for page in pages:
            pages_to_sections[page].append(index)

    teaching_text: dict[int, str] = defaultdict(str)
    for block in blocks:
        if block.kind in {BlockKind.PARAGRAPH, BlockKind.LIST_ITEM, BlockKind.HEADING}:
            teaching_text[block.section_index] += " " + block.normalized_text.lower()

    for position, block in enumerate(blocks):
        if block.kind != BlockKind.INDEX_ENTRY:
            continue
        locators = block.locator.get("index_pages")
        term = str(block.locator.get("index_term") or "").lower()
        if not isinstance(locators, list) or not term:
            continue
        linked: list[int] = []
        for page in locators:
            candidates = pages_to_sections.get(int(page), [])
            if len(candidates) > 1 and term:
                matched = [section for section in candidates if term in teaching_text[section]]
                candidates = matched or candidates
            linked.extend(candidates)
        locator = dict(block.locator)
        locator["index_sections"] = list(dict.fromkeys(linked))
        blocks[position] = replace(block, locator=locator)


def detect_language(blocks: list[Block] | tuple[Block, ...], sample_words: int = 20000) -> str:
    """Coarse English detection by stopword density. Returns "en" or "und" (undetermined)."""
    words: list[str] = []
    for block in blocks:
        if block.is_substantive:
            words.extend(block.normalized_text.lower().split())
            if len(words) >= sample_words:
                break
    if len(words) < 50:
        return "und"
    ratio = sum(1 for word in words if word in _ENGLISH_STOPWORDS) / len(words)
    return "en" if ratio >= 0.12 else "und"


def build_document(
    parsed: ParsedDocument, config: IngestionConfiguration, parser_version: str
) -> IngestedDocument:
    return _StructureBuilder(parsed, config).build(parser_version)

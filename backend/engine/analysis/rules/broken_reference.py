import re
from collections.abc import Iterator

from engine.analysis.context import AnalysisContext
from engine.analysis.rules import clamp, severity_for
from engine.analysis.schemas import Evidence, EvidenceBasis, Finding
from engine.ingestion.schemas import BlockKind

_CHAPTER_REFERENCE = re.compile(r"\b(?:chapters?|chap\.)\s+(\d{1,3}|[ivxlc]{1,7})\b", re.I)
_SECTION_REFERENCE = re.compile(
    r"(?:\bsections?|\bsecs?\.|\bsect\.|\u00a7)\s*(\d{1,3}(?:\.\d{1,3})*)", re.I
)
_APPENDIX_REFERENCE = re.compile(r"\b[Aa]ppendix\s+([A-Z]|\d{1,2})\b")
_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}


def _roman_to_int(text: str) -> int | None:
    total, previous = 0, 0
    for character in reversed(text.lower()):
        value = _ROMAN.get(character)
        if value is None:
            return None
        total = total - value if value < previous else total + value
        previous = max(previous, value)
    return total or None


def _references(text: str) -> Iterator[tuple[str, str, int, int]]:
    """Yield (kind, target, start, end) for every section-like reference in ``text``."""
    for kind, pattern in (
        ("chapter", _CHAPTER_REFERENCE),
        ("section", _SECTION_REFERENCE),
        ("appendix", _APPENDIX_REFERENCE),
    ):
        for match in pattern.finditer(text):
            yield kind, match.group(1).rstrip("."), match.start(), match.end()


class BrokenSectionReferenceRule:
    """A reference such as "Section 3.2" or "Chapter 7" points to no numbered section."""

    identifier = "BROKEN_SECTION_REFERENCE"
    version = "1.0"

    def evaluate(self, context: AnalysisContext) -> list[Finding]:
        numbers = {s.number.lower() for s in context.sections if s.number}
        if not numbers:
            # Without numbered headings no reference can be verified; stay silent.
            return []
        chapters = {number.split(".")[0] for number in numbers}
        findings: list[Finding] = []
        for block in context.annotated.blocks:
            if block.block.kind == BlockKind.HEADING:
                continue
            for kind, target, start, end in _references(block.text):
                if self._resolves(kind, target.lower(), numbers, chapters):
                    continue
                score = clamp(0.8 if kind != "chapter" or not target.isdigit() else 0.85)
                reference = block.text[start:end]
                findings.append(
                    Finding(
                        rule=self.identifier,
                        rule_version=self.version,
                        severity=severity_for(score),
                        evidence_score=score,
                        title=f"Reference to \u201c{reference}\u201d cannot be resolved",
                        description=(
                            f"The text refers to \u201c{reference}\u201d in "
                            f"{context.section_label(block.block.section_index)}, but no "
                            f"{kind} with that number was found in the document structure. "
                            "The target may have been renumbered or removed."
                        ),
                        dedup_key=f"{self.identifier}:{block.block.position}:{start}",
                        section_index=block.block.section_index,
                        block_position=block.block.position,
                        evidence=(
                            Evidence(
                                basis=EvidenceBasis.OBSERVED,
                                kind="reference",
                                description=f"Reference to {kind} {target}.",
                                block_position=block.block.position,
                                start=start,
                                end=end,
                                section_index=block.block.section_index,
                            ),
                            Evidence(
                                basis=EvidenceBasis.INFERRED,
                                kind="known_numbers",
                                description=(
                                    "Numbered sections found: "
                                    + ", ".join(sorted(numbers, key=_natural_key)[:30])
                                ),
                            ),
                        ),
                    )
                )
        return findings

    @staticmethod
    def _resolves(kind: str, target: str, numbers: set[str], chapters: set[str]) -> bool:
        if kind == "chapter":
            if target in chapters:
                return True
            roman = _roman_to_int(target) if not target.isdigit() else None
            if roman is not None and str(roman) in chapters:
                return True
            return target.isdigit() and any(_roman_to_int(c) == int(target) for c in chapters)
        if kind == "appendix":
            return target in numbers
        return target in numbers or (target.isdigit() and target in chapters)


def _natural_key(number: str) -> tuple[tuple[int, str], ...]:
    return tuple((int(part), "") if part.isdigit() else (0, part) for part in number.split("."))

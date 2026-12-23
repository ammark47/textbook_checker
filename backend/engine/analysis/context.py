"""Read-only view over intermediate analysis results, shared by scorers and rules."""

import functools
import re
from collections import defaultdict
from dataclasses import dataclass

from engine.analysis.annotation import AnnotatedBlock, AnnotatedDocument
from engine.analysis.configuration import AnalysisConfiguration
from engine.analysis.relations import RelationIndex
from engine.analysis.schemas import Concept, Dependency, Occurrence
from engine.ingestion.schemas import SectionKind, SectionNode

# Sections that are apparatus rather than teaching content; excluded from comparisons.
APPARATUS_SECTION_KINDS = frozenset(
    {SectionKind.GLOSSARY, SectionKind.FRONT_MATTER, SectionKind.BACK_MATTER}
)
_EXERCISE_HEADING = re.compile(
    r"^(exercises|problems|practice problems|review questions|questions|check your "
    r"understanding|self[- ]test|self-check questions|critical thinking questions|"
    r"key concepts and summary|summary)\b",
    re.I,
)


def is_teaching_section(section: SectionNode) -> bool:
    """True for chapter and section content that should drive key-section and density scores."""
    if section.kind in APPARATUS_SECTION_KINDS:
        return False
    heading = section.heading.strip()
    return _EXERCISE_HEADING.match(heading) is None


@dataclass(frozen=True)
class AnalysisContext:
    annotated: AnnotatedDocument
    config: AnalysisConfiguration
    concepts: tuple[Concept, ...]
    occurrences: tuple[Occurrence, ...]
    relations: RelationIndex
    prerequisites: tuple[Dependency, ...]
    definiens_introduced: frozenset[int] = frozenset()

    @property
    def sections(self) -> tuple[SectionNode, ...]:
        return self.annotated.document.sections

    @functools.cached_property
    def blocks_by_position(self) -> dict[int, AnnotatedBlock]:
        return {block.block.position: block for block in self.annotated.blocks}

    @functools.cached_property
    def occurrences_by_concept(self) -> tuple[tuple[int, ...], ...]:
        grouped: list[list[int]] = [[] for _ in self.concepts]
        for index, occurrence in enumerate(self.occurrences):
            grouped[occurrence.concept].append(index)
        return tuple(tuple(items) for items in grouped)

    @functools.cached_property
    def occurrences_by_block(self) -> dict[int, tuple[int, ...]]:
        grouped: dict[int, list[int]] = defaultdict(list)
        for index, occurrence in enumerate(self.occurrences):
            grouped[occurrence.block_position].append(index)
        return {position: tuple(items) for position, items in grouped.items()}

    @functools.cached_property
    def teaching_sections(self) -> frozenset[int]:
        return frozenset(section.index for section in self.sections if is_teaching_section(section))

    @functools.cached_property
    def section_words(self) -> dict[int, int]:
        """Substantive words per section (the section's own blocks, not descendants)."""
        words: dict[int, int] = defaultdict(int)
        for block in self.annotated.document.blocks:
            if block.is_substantive:
                words[block.section_index] += block.word_count
        return dict(words)

    @functools.cached_property
    def max_significance(self) -> float:
        return max((concept.significance for concept in self.concepts), default=0.0) or 1.0

    def normalized_significance(self, concept: int) -> float:
        return self.concepts[concept].significance / self.max_significance

    def section_label(self, index: int | None) -> str:
        if index is None:
            return "the document"
        section = self.sections[index]
        heading = section.heading.strip()
        if section.number and section.number not in heading:
            heading = f"{section.number} {heading}"
        return f"\u201c{heading}\u201d" if heading else f"section {index + 1}"

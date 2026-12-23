"""Concept relatedness R(c) exactly as defined by Agrawal et al. (2012).

Two concepts are related when they co-occur within a window of ``l`` words in at least ``e``
distinct sections (defaults l=500, e=2). The relation is symmetric and, following the paper,
R(c) includes c itself, so |R(c)| = 1 + number of related concepts.

Glossary occurrences are ignored: adjacent glossary entries would otherwise relate unrelated
terms. Occurrences in front matter, back matter, glossaries, and exercise summaries are also
ignored so apparatus cannot create related pairs or key-section windows.
"""

from collections import Counter, defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from engine.analysis.schemas import Occurrence, OccurrenceType, Relation


@dataclass(frozen=True, slots=True)
class RelationIndex:
    # related[c] = R(c) without c itself.
    related: tuple[frozenset[int], ...]
    shared_sections: dict[tuple[int, int], int]

    def size(self, concept: int) -> int:
        """|R(c)| as used in the paper's significance (includes c)."""
        return len(self.related[concept]) + 1

    def edges(self, limit: int | None = None) -> list[Relation]:
        ordered = sorted(self.shared_sections.items(), key=lambda item: (-item[1], item[0]))
        if limit is not None:
            ordered = ordered[:limit]
        return [Relation(first=a, second=b, shared_sections=n) for (a, b), n in ordered]


def compute_relations(
    occurrences: Sequence[Occurrence],
    concept_count: int,
    *,
    window_words: int,
    min_sections: int,
    allowed_sections: Collection[int] | None = None,
) -> RelationIndex:
    by_section: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for occurrence in occurrences:
        if occurrence.occurrence_type in {OccurrenceType.GLOSSARY, OccurrenceType.INDEX}:
            continue
        if allowed_sections is not None and occurrence.section_index not in allowed_sections:
            continue
        by_section[occurrence.section_index].append((occurrence.word_index, occurrence.concept))

    section_counts: Counter[tuple[int, int]] = Counter()
    for items in by_section.values():
        items.sort()
        pairs: set[tuple[int, int]] = set()
        start = 0
        for end, (position, concept) in enumerate(items):
            # Two-pointer sweep: items[start:end] are within the window before ``position``.
            while position - items[start][0] > window_words:
                start += 1
            for _, other in items[start:end]:
                if other != concept:
                    pairs.add((other, concept) if other < concept else (concept, other))
        section_counts.update(pairs)

    shared = {pair: n for pair, n in section_counts.items() if n >= min_sections}
    related: list[set[int]] = [set() for _ in range(concept_count)]
    for first, second in shared:
        related[first].add(second)
        related[second].add(first)
    return RelationIndex(
        related=tuple(frozenset(items) for items in related), shared_sections=shared
    )

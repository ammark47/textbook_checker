"""Per-concept summaries combining occurrences and relatedness.

Implements the paper's quantities:

* freq(c, i): occurrences of c in section i (glossary entries excluded),
* lambda(c, i) = freq(c, i) * |R(c)|  (significance of c in section i),
* k_c = argmax_i lambda(c, i)  (key section; earliest section on ties).

and the explanation summary used by the diagnostic rules (first explanation, uses before it).
"""

import dataclasses
from collections import Counter
from collections.abc import Sequence

from engine.analysis.concepts import ConceptEntry
from engine.analysis.explanations import GLOSSARY_HEADWORD
from engine.analysis.relations import RelationIndex
from engine.analysis.schemas import (
    EXPLAINING_TYPES,
    USE_TYPES,
    Concept,
    ExplanationStatus,
    Occurrence,
    OccurrenceType,
)


def drop_unmatched(
    entries: Sequence[ConceptEntry], occurrences: Sequence[Occurrence]
) -> tuple[list[ConceptEntry], list[Occurrence]]:
    """Remove concepts that were never matched and renumber occurrences accordingly."""
    used = sorted({occurrence.concept for occurrence in occurrences})
    if len(used) == len(entries):
        return list(entries), list(occurrences)
    renumber = {old: new for new, old in enumerate(used)}
    return (
        [entries[old] for old in used],
        [dataclasses.replace(o, concept=renumber[o.concept]) for o in occurrences],
    )


def _status(occurrences: Sequence[Occurrence], assumed: bool) -> ExplanationStatus:
    if assumed:
        return ExplanationStatus.ASSUMED
    types = {o.occurrence_type for o in occurrences}
    if OccurrenceType.DEFINITION in types:
        return ExplanationStatus.DEFINED
    if OccurrenceType.EXPLANATION in types:
        return ExplanationStatus.EXPLAINED
    if any(o.detection_method == GLOSSARY_HEADWORD for o in occurrences):
        return ExplanationStatus.GLOSSARY_ONLY
    return ExplanationStatus.UNEXPLAINED


def build_concepts(
    entries: Sequence[ConceptEntry],
    occurrences: Sequence[Occurrence],
    relations: RelationIndex,
    assumed_keys: set[str],
    teaching_sections: set[int] | frozenset[int] | None = None,
) -> tuple[Concept, ...]:
    by_concept: list[list[int]] = [[] for _ in entries]
    for index, occurrence in enumerate(occurrences):
        by_concept[occurrence.concept].append(index)

    concepts: list[Concept] = []
    for index, entry in enumerate(entries):
        own = [occurrences[i] for i in by_concept[index]]
        frequency = Counter(
            o.section_index
            for o in own
            if o.occurrence_type not in {OccurrenceType.GLOSSARY, OccurrenceType.INDEX}
            and (teaching_sections is None or o.section_index in teaching_sections)
        )
        key_section = (
            min(frequency, key=lambda section: (-frequency[section], section))
            if frequency
            else None
        )
        significance = (
            frequency[key_section] * relations.size(index) if key_section is not None else 0.0
        )
        first_occurrence = next(
            (
                i
                for i in by_concept[index]
                if occurrences[i].occurrence_type
                not in {OccurrenceType.GLOSSARY, OccurrenceType.INDEX}
            ),
            by_concept[index][0] if by_concept[index] else None,
        )
        first_explanation = next(
            (i for i in by_concept[index] if occurrences[i].occurrence_type in EXPLAINING_TYPES),
            None,
        )
        uses_before = (
            sum(
                1
                for i in by_concept[index]
                if i < first_explanation and occurrences[i].occurrence_type in USE_TYPES
            )
            if first_explanation is not None
            else 0
        )
        types = Counter(o.occurrence_type for o in own)
        assumed = entry.key in assumed_keys or any(alias in assumed_keys for alias in entry.aliases)
        status = _status(own, assumed)
        # A definition, explaining section, or glossary entry is itself an author signal.
        diagnostic = entry.diagnostic or status in {
            ExplanationStatus.DEFINED,
            ExplanationStatus.EXPLAINED,
            ExplanationStatus.GLOSSARY_ONLY,
        }
        concepts.append(
            Concept(
                index=index,
                normalized_name=entry.key,
                canonical_name=entry.canonical_name,
                aliases=entry.aliases,
                sources=entry.sources,
                diagnostic=diagnostic,
                occurrence_count=len(own),
                significance=float(significance),
                key_section=key_section,
                frequency_by_section=dict(sorted(frequency.items())),
                related_count=len(relations.related[index]),
                explanation_status=status,
                first_occurrence=first_occurrence,
                first_explanation=first_explanation,
                uses_before_explanation=uses_before,
                statistics={
                    **entry.statistics,
                    "sources": sorted(entry.sources),
                    "occurrences_by_type": {str(t): n for t, n in sorted(types.items())},
                    "section_count": len(frequency),
                    "diagnostic": diagnostic,
                },
            )
        )
    return tuple(concepts)

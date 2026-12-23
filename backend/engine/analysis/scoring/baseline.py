"""An interpretable alternative to the paper's score, built on detected explanations.

Each section gets six components in [0, 1], combined with ``BaselineWeights``:

* unexplained: share of concepts used in the section that are never explained,
* uses_before_explanation: share of concept uses that precede the concept's first explanation,
* explanation_distance: how far ahead (in sections) those explanations are, normalized,
* significance: mean normalized significance of the problematic concepts,
* density: new concepts per 1,000 words, relative to the densest section,
* unmet_prerequisites: share of used concepts with a prerequisite not yet explained.

Unlike the paper's score, this uses the explanation detector instead of assuming that a concept
is explained where it is most frequent. It is a heuristic for ranking, not a validated measure.
"""

import dataclasses
from collections import defaultdict

from engine.analysis.context import APPARATUS_SECTION_KINDS, AnalysisContext
from engine.analysis.schemas import USE_TYPES, ExplanationStatus, OccurrenceType
from engine.analysis.scoring import ScoringOutput

_SKIPPED_TYPES = frozenset({OccurrenceType.GLOSSARY, OccurrenceType.PREVIEW, OccurrenceType.INDEX})


class BaselineScorer:
    name = "baseline"

    def score(self, context: AnalysisContext) -> ScoringOutput:
        concepts = context.concepts
        occurrences = context.occurrences
        order = {section.index: rank for rank, section in enumerate(context.sections)}
        span = max(len(context.sections) - 1, 1)
        unmet_by_concept = self._unmet_prerequisites(context)

        used: dict[int, set[int]] = defaultdict(set)
        uses: dict[int, int] = defaultdict(int)
        premature: dict[int, list[tuple[int, float]]] = defaultdict(list)
        new_concepts: dict[int, int] = defaultdict(int)
        concept_burden: dict[int, float] = defaultdict(float)

        for concept in concepts:
            if concept.first_occurrence is not None and not concept.is_assumed:
                new_concepts[occurrences[concept.first_occurrence].section_index] += 1
        for index, occurrence in enumerate(occurrences):
            concept = concepts[occurrence.concept]
            if concept.is_assumed or occurrence.occurrence_type in _SKIPPED_TYPES:
                continue
            section = occurrence.section_index
            used[section].add(concept.index)
            if occurrence.occurrence_type not in USE_TYPES:
                continue
            uses[section] += 1
            explanation = concept.first_explanation
            if explanation is not None and index < explanation:
                target = occurrences[explanation].section_index
                distance = max(order[target] - order[section], 0) / span
                premature[section].append((concept.index, distance))
                concept_burden[concept.index] += context.normalized_significance(concept.index)
            elif concept.explanation_status == ExplanationStatus.UNEXPLAINED:
                concept_burden[concept.index] += context.normalized_significance(concept.index)

        densities = {
            section: new_concepts[section] * 1000 / words
            for section, words in context.section_words.items()
            if words and context.sections[section].kind not in APPARATUS_SECTION_KINDS
        }
        max_density = max(densities.values(), default=0.0) or 1.0
        weights = dataclasses.asdict(context.config.baseline_weights)
        weight_total = sum(weights.values())

        section_scores: dict[int, float] = {}
        components: dict[int, dict[str, float]] = {}
        contributing: dict[int, list[dict[str, object]]] = {}
        for node in context.sections:
            current = node.index
            concepts_used = used.get(current, set())
            unexplained = {
                c
                for c in concepts_used
                if concepts[c].explanation_status == ExplanationStatus.UNEXPLAINED
            }
            early = premature.get(current, [])
            problematic = unexplained | {c for c, _ in early}
            unmet = sum(1 for c in concepts_used if unmet_by_concept.get(c, 0) > order[current])
            parts = {
                "unexplained": len(unexplained) / len(concepts_used) if concepts_used else 0.0,
                "uses_before_explanation": len(early) / uses[current] if uses[current] else 0.0,
                "explanation_distance": (
                    sum(distance for _, distance in early) / len(early) if early else 0.0
                ),
                "significance": (
                    sum(context.normalized_significance(c) for c in problematic) / len(problematic)
                    if problematic
                    else 0.0
                ),
                "density": densities.get(current, 0.0) / max_density,
                "unmet_prerequisites": unmet / len(concepts_used) if concepts_used else 0.0,
            }
            components[current] = {name: round(value, 4) for name, value in parts.items()}
            section_scores[current] = (
                sum(weights[name] * value for name, value in parts.items()) / weight_total
            )
            contributing[current] = [
                {
                    "concept": concepts[c].canonical_name,
                    "normalized_name": concepts[c].normalized_name,
                    "reason": "unexplained" if c in unexplained else "used_before_explanation",
                }
                for c in sorted(problematic, key=lambda c: (-concepts[c].significance, c))[:5]
            ]
        return ScoringOutput(
            section_scores=section_scores,
            concept_burden=dict(concept_burden),
            contributing=contributing,
            components=components,
        )

    @staticmethod
    def _unmet_prerequisites(context: AnalysisContext) -> dict[int, int]:
        """For each concept, the latest reading-order rank at which a prerequisite is explained.

        A concept used in a section ranked before that value has an unmet prerequisite.
        Unexplained prerequisites count as never explained (rank beyond the last section).
        """
        order = {section.index: rank for rank, section in enumerate(context.sections)}
        never = len(context.sections)
        latest: dict[int, int] = {}
        for edge in context.prerequisites:
            prerequisite = context.concepts[edge.prerequisite]
            if prerequisite.is_assumed:
                continue
            if prerequisite.first_explanation is None:
                rank = never
            else:
                section = context.occurrences[prerequisite.first_explanation].section_index
                rank = order[section]
            latest[edge.dependent] = max(latest.get(edge.dependent, -1), rank)
        return latest

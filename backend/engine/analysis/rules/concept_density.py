import statistics
from collections import defaultdict

from engine.analysis.context import AnalysisContext, is_teaching_section
from engine.analysis.rules import clamp, severity_for
from engine.analysis.schemas import (
    Concept,
    Evidence,
    EvidenceBasis,
    ExplanationStatus,
    Finding,
    OccurrenceType,
)
from engine.ingestion.schemas import SectionKind

# Consistency constant that makes the MAD a consistent estimator of the standard deviation.
_MAD_SCALE = 1.4826
_MIN_COMPARABLE_SECTIONS = 4
_NAMED_CONCEPTS = 10


class HighConceptDensityRule:
    """A section introduces new concepts at an unusually high rate compared with comparable
    sections (robust z-score of new concepts per 1,000 words above a threshold)."""

    identifier = "HIGH_CONCEPT_DENSITY"
    version = "1.0"

    def evaluate(self, context: AnalysisContext) -> list[Finding]:
        config = context.config
        introduced: dict[int, list[int]] = defaultdict(list)
        for concept in context.concepts:
            if concept.is_assumed or not self._is_new_terminology(context, concept):
                continue
            first = next(
                (
                    context.occurrences[i]
                    for i in context.occurrences_by_concept[concept.index]
                    if context.occurrences[i].occurrence_type
                    not in {OccurrenceType.GLOSSARY, OccurrenceType.PREVIEW, OccurrenceType.INDEX}
                ),
                None,
            )
            if first is not None:
                introduced[first.section_index].append(concept.index)

        comparable = {
            section.index: introduced[section.index]
            for section in context.sections
            if is_teaching_section(section)
            and section.kind != SectionKind.SYNTHETIC
            and context.section_words.get(section.index, 0) >= config.density_min_section_words
        }
        if len(comparable) < _MIN_COMPARABLE_SECTIONS:
            return []
        density = {
            index: len(concepts) * 1000 / context.section_words[index]
            for index, concepts in comparable.items()
        }
        values = list(density.values())
        median = statistics.median(values)
        # An over-segmented book can drive the median to zero; density outliers are then noise.
        if median == 0:
            return []
        deviations = [abs(value - median) for value in values]
        scale = _MAD_SCALE * statistics.median(deviations) or statistics.fmean(deviations)
        if not scale:
            return []

        findings: list[Finding] = []
        for index, value in density.items():
            robust_z = (value - median) / scale
            new_concepts = comparable[index]
            if (
                robust_z < config.density_mad_threshold
                or len(new_concepts) < config.density_min_new_concepts
            ):
                continue
            score = clamp(0.45 + 0.1 * (robust_z - config.density_mad_threshold))
            names = [
                context.concepts[c].canonical_name
                for c in sorted(new_concepts, key=lambda c: -context.concepts[c].significance)
            ][:_NAMED_CONCEPTS]
            findings.append(
                Finding(
                    rule=self.identifier,
                    rule_version=self.version,
                    severity=severity_for(score),
                    evidence_score=score,
                    title=f"{context.section_label(index)} introduces many new concepts",
                    description=(
                        f"{context.section_label(index)} introduces {len(new_concepts)} new "
                        f"concepts ({value:.1f} per 1,000 words; the median section has "
                        f"{median:.1f}). Consider splitting it or spreading the new "
                        f"terminology. Most significant: {', '.join(names)}."
                    ),
                    dedup_key=f"{self.identifier}:{index}",
                    section_index=index,
                    evidence=(
                        Evidence(
                            basis=EvidenceBasis.INFERRED,
                            kind="density",
                            description="New concepts per 1,000 words in this section.",
                            section_index=index,
                            value=round(value, 3),
                        ),
                        Evidence(
                            basis=EvidenceBasis.INFERRED,
                            kind="median_density",
                            description="Median density across comparable sections.",
                            value=round(median, 3),
                        ),
                        Evidence(
                            basis=EvidenceBasis.HEURISTIC,
                            kind="robust_z_score",
                            description=(
                                f"Robust z-score (median/MAD); threshold "
                                f"{config.density_mad_threshold}."
                            ),
                            value=round(robust_z, 3),
                        ),
                    ),
                )
            )
        return findings

    @staticmethod
    def _is_new_terminology(context: AnalysisContext, concept: Concept) -> bool:
        """Unfamiliar terms, or familiar words the book explicitly defines ("force")."""
        return concept.diagnostic or concept.explanation_status == ExplanationStatus.DEFINED

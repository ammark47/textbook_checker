from engine.analysis.context import AnalysisContext
from engine.analysis.rules import clamp, severity_for
from engine.analysis.rules.non_terminology import should_skip_terminology_finding
from engine.analysis.schemas import USE_TYPES, Evidence, EvidenceBasis, Finding, OccurrenceType

# Uses this close to the explanation (same section) are ordinary writing, not a burden.
_NEAR_WORDS = 100
_MAX_USE_EVIDENCE = 5


class UseBeforeExplanationRule:
    """A concept is used (outside previews, TOC, and glossary) before it is first explained."""

    identifier = "USE_BEFORE_EXPLANATION"
    version = "1.0"

    def evaluate(self, context: AnalysisContext) -> list[Finding]:
        config = context.config
        occurrences = context.occurrences
        order = {section.index: rank for rank, section in enumerate(context.sections)}
        findings: list[Finding] = []
        for concept in context.concepts:
            explanation_index = concept.first_explanation
            if concept.is_assumed or explanation_index is None or not concept.diagnostic:
                continue
            if should_skip_terminology_finding(concept.canonical_name, concept.normalized_name):
                continue
            explanation = occurrences[explanation_index]
            # Same-section definitions are ordinary section openings; earlier mentions are not
            # treated as use-before burden when the section itself introduces the term.
            if (
                occurrences[concept.first_occurrence].section_index
                == explanation.section_index
                and explanation.occurrence_type == OccurrenceType.DEFINITION
            ):
                continue
            early = [
                occurrences[i]
                for i in context.occurrences_by_concept[concept.index]
                if i < explanation_index and occurrences[i].occurrence_type in USE_TYPES
            ]
            if len(early) < config.use_before_explanation_min_uses:
                continue
            first = early[0]
            words_ahead = explanation.word_index - first.word_index
            sections_ahead = order[explanation.section_index] - order[first.section_index]
            if sections_ahead == 0 and words_ahead < _NEAR_WORDS:
                continue

            distance = max(min(sections_ahead / 3, 1.0), min(words_ahead / 3000, 1.0))
            score = clamp(
                0.3 * explanation.evidence_score
                + 0.3 * min(len(early) / 5, 1.0)
                + 0.25 * distance
                + 0.15 * context.normalized_significance(concept.index)
            )
            name = concept.canonical_name
            evidence = [
                Evidence(
                    basis=EvidenceBasis.OBSERVED,
                    kind="use_before_explanation",
                    description=f"Use of \u201c{name}\u201d before its explanation.",
                    block_position=use.block_position,
                    start=use.start,
                    end=use.end,
                    section_index=use.section_index,
                )
                for use in early[:_MAX_USE_EVIDENCE]
            ]
            evidence.append(
                Evidence(
                    basis=EvidenceBasis.HEURISTIC,
                    kind="first_explanation",
                    description=f"First likely explanation ({explanation.detection_method}).",
                    block_position=explanation.block_position,
                    start=explanation.start,
                    end=explanation.end,
                    section_index=explanation.section_index,
                    value=explanation.evidence_score,
                )
            )
            evidence.append(
                Evidence(
                    basis=EvidenceBasis.INFERRED,
                    kind="distance",
                    description="Words between the first use and the first explanation.",
                    value=float(words_ahead),
                )
            )
            uses = "once" if len(early) == 1 else f"{len(early)} times"
            findings.append(
                Finding(
                    rule=self.identifier,
                    rule_version=self.version,
                    severity=severity_for(score),
                    evidence_score=score,
                    title=f"\u201c{name}\u201d is used before it is explained",
                    description=(
                        f"\u201c{name}\u201d is used {uses} starting in "
                        f"{context.section_label(first.section_index)}, but its first likely "
                        f"explanation appears later in "
                        f"{context.section_label(explanation.section_index)}. Consider "
                        "introducing it earlier or adding a brief forward reference."
                    ),
                    dedup_key=f"{self.identifier}:{concept.normalized_name}",
                    section_index=first.section_index,
                    block_position=first.block_position,
                    concept=concept.index,
                    evidence=tuple(evidence),
                )
            )
        return findings

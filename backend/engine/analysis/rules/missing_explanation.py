import re
from functools import cache
from importlib import resources

from engine.analysis.concepts import join_words
from engine.analysis.context import AnalysisContext
from engine.analysis.rules import clamp, severity_for
from engine.analysis.schemas import (
    USE_TYPES,
    Evidence,
    EvidenceBasis,
    ExplanationStatus,
    Finding,
)

_PROPER_NAME_PHRASE = re.compile(r"^[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+$")


@cache
def _quality_denylist_substrings() -> tuple[str, ...]:
    text = (
        resources.files("engine.resources")
        .joinpath("quality_denylist_patterns.txt")
        .read_text(encoding="utf-8")
    )
    return tuple(
        line.strip().lower()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    )


_SECONDARY_MACRO_SCORE = 0.82


@cache
def _secondary_macro_phrases() -> frozenset[str]:
    text = (
        resources.files("engine.resources")
        .joinpath("secondary_macro_phrases.txt")
        .read_text(encoding="utf-8")
    )
    return frozenset(
        join_words(line.strip().lower().split())
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    )


def _skip_as_non_terminology(concept_name: str, normalized_name: str) -> bool:
    if _PROPER_NAME_PHRASE.match(concept_name.strip()):
        return True
    normalized = normalized_name.lower()
    return any(substring in normalized for substring in _quality_denylist_substrings())


class MissingExplanationRule:
    """A significant, frequently used concept has no definition, explanation, or glossary entry."""

    identifier = "MISSING_EXPLANATION"
    version = "1.0"

    def evaluate(self, context: AnalysisContext) -> list[Finding]:
        config = context.config
        occurrences = context.occurrences
        findings: list[Finding] = []
        for concept in context.concepts:
            if concept.explanation_status != ExplanationStatus.UNEXPLAINED:
                continue
            if not concept.diagnostic:
                continue
            if _skip_as_non_terminology(concept.canonical_name, concept.normalized_name):
                continue
            if concept.index in context.definiens_introduced:
                continue
            uses = [
                occurrences[i]
                for i in context.occurrences_by_concept[concept.index]
                if occurrences[i].occurrence_type in USE_TYPES
            ]
            sections = {use.section_index for use in uses}
            if (
                len(uses) < config.missing_explanation_min_occurrences
                or len(sections) < config.missing_explanation_min_sections
            ):
                continue
            score = clamp(
                0.35
                + 0.35 * min(len(uses) / (3 * config.missing_explanation_min_occurrences), 1.0)
                + 0.3 * context.normalized_significance(concept.index)
            )
            if concept.normalized_name in _secondary_macro_phrases():
                score = clamp(score * _SECONDARY_MACRO_SCORE)
            name = concept.canonical_name
            first = uses[0]
            findings.append(
                Finding(
                    rule=self.identifier,
                    rule_version=self.version,
                    severity=severity_for(score),
                    evidence_score=score,
                    title=f"\u201c{name}\u201d is never explained",
                    description=(
                        f"\u201c{name}\u201d is used {len(uses)} times across {len(sections)} "
                        "sections, but no definition, explanation, or glossary entry was "
                        "found. Consider defining it where it is first used, or mark it as "
                        "assumed knowledge."
                    ),
                    dedup_key=f"{self.identifier}:{concept.normalized_name}",
                    section_index=concept.key_section,
                    block_position=first.block_position,
                    concept=concept.index,
                    evidence=(
                        Evidence(
                            basis=EvidenceBasis.OBSERVED,
                            kind="first_use",
                            description=f"First use of \u201c{name}\u201d.",
                            block_position=first.block_position,
                            start=first.start,
                            end=first.end,
                            section_index=first.section_index,
                        ),
                        Evidence(
                            basis=EvidenceBasis.INFERRED,
                            kind="use_count",
                            description="Uses outside previews, glossary, and navigation.",
                            value=float(len(uses)),
                        ),
                        Evidence(
                            basis=EvidenceBasis.HEURISTIC,
                            kind="no_explanation_detected",
                            description=(
                                "No definition pattern, explaining heading, or glossary entry "
                                "was detected for this concept."
                            ),
                        ),
                    ),
                )
            )
        return findings

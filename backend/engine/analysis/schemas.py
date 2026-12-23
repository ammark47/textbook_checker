"""Analysis results. Plain frozen dataclasses; the application layer maps them to models.

Positions refer to the ingested document: ``block_position`` is ``Block.position``,
``section_index`` is ``SectionNode.index``, and ``start``/``end`` are character offsets into
``Block.normalized_text``. Concepts are referenced by their index in ``AnalysisResult.concepts``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from engine.analysis.configuration import AnalysisConfiguration


class OccurrenceType(StrEnum):
    MENTION = "MENTION"
    DEFINITION = "DEFINITION"
    EXPLANATION = "EXPLANATION"
    EXAMPLE = "EXAMPLE"
    EXERCISE = "EXERCISE"
    CROSS_REFERENCE = "CROSS_REFERENCE"
    PREVIEW = "PREVIEW"
    GLOSSARY = "GLOSSARY"
    INDEX = "INDEX"


# Occurrences that establish what a concept means.
EXPLAINING_TYPES = frozenset({OccurrenceType.DEFINITION, OccurrenceType.EXPLANATION})
# Occurrences where the reader is expected to already understand the concept.
USE_TYPES = frozenset({OccurrenceType.MENTION, OccurrenceType.EXAMPLE, OccurrenceType.EXERCISE})


class ExplanationStatus(StrEnum):
    EXPLAINED = "EXPLAINED"
    DEFINED = "DEFINED"
    GLOSSARY_ONLY = "GLOSSARY_ONLY"
    UNEXPLAINED = "UNEXPLAINED"
    ASSUMED = "ASSUMED"


class RelationType(StrEnum):
    RELATED = "RELATED"
    PREREQUISITE = "PREREQUISITE"


class DependencyStatus(StrEnum):
    CANDIDATE = "CANDIDATE"
    EXPLICIT = "EXPLICIT"


class Severity(StrEnum):
    INFO = "INFO"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class EvidenceBasis(StrEnum):
    """How an evidence item was obtained.

    OBSERVED: directly present in the text (a token span, a reference string).
    INFERRED: derived deterministically from observations (counts, reading order, structure).
    HEURISTIC: produced by a heuristic that can be wrong (definition patterns, thresholds).
    """

    OBSERVED = "OBSERVED"
    INFERRED = "INFERRED"
    HEURISTIC = "HEURISTIC"


@dataclass(frozen=True, slots=True)
class Occurrence:
    concept: int
    block_position: int
    section_index: int
    start: int
    end: int
    word_index: int
    occurrence_type: OccurrenceType
    detection_method: str
    evidence_score: float


@dataclass(frozen=True, slots=True)
class Concept:
    index: int
    normalized_name: str
    canonical_name: str
    aliases: tuple[str, ...]
    sources: frozenset[str]
    diagnostic: bool
    occurrence_count: int
    # Agrawal et al. significance lambda(c, k_c) = freq(c, k_c) * |R(c)|.
    significance: float
    key_section: int | None
    frequency_by_section: Mapping[int, int]
    related_count: int
    explanation_status: ExplanationStatus
    # Indices into ``AnalysisResult.occurrences``.
    first_occurrence: int | None
    first_explanation: int | None
    uses_before_explanation: int
    attributed_burden: float = 0.0
    statistics: Mapping[str, Any] = field(default_factory=dict)

    @property
    def is_assumed(self) -> bool:
        return self.explanation_status == ExplanationStatus.ASSUMED


@dataclass(frozen=True, slots=True)
class Relation:
    """Symmetric co-occurrence relation (``first < second``) from Agrawal et al. R(c)."""

    first: int
    second: int
    shared_sections: int


@dataclass(frozen=True, slots=True)
class Dependency:
    prerequisite: int
    dependent: int
    relation_type: RelationType
    status: DependencyStatus
    detection_method: str
    evidence_score: float
    evidence: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SectionScore:
    section_index: int
    score: float
    share: float
    rank: int
    components: Mapping[str, float]
    contributing_factors: tuple[Mapping[str, Any], ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Evidence:
    basis: EvidenceBasis
    kind: str
    description: str
    block_position: int | None = None
    start: int | None = None
    end: int | None = None
    section_index: int | None = None
    value: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            key: value
            for key, value in (
                ("basis", self.basis.value),
                ("kind", self.kind),
                ("description", self.description),
                ("block_position", self.block_position),
                ("start", self.start),
                ("end", self.end),
                ("section_index", self.section_index),
                ("value", self.value),
            )
            if value is not None
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class Finding:
    rule: str
    rule_version: str
    severity: Severity
    # Heuristic strength of evidence in [0, 1]; not a calibrated probability.
    evidence_score: float
    title: str
    description: str
    dedup_key: str
    section_index: int | None = None
    block_position: int | None = None
    concept: int | None = None
    evidence: tuple[Evidence, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class AnalysisResult:
    engine_version: str
    model_version: str
    configuration: AnalysisConfiguration
    concepts: tuple[Concept, ...]
    occurrences: tuple[Occurrence, ...]
    relations: tuple[Relation, ...]
    dependencies: tuple[Dependency, ...]
    section_scores: tuple[SectionScore, ...]
    findings: tuple[Finding, ...]
    book_burden: float
    statistics: Mapping[str, Any]

    @property
    def configuration_fingerprint(self) -> str:
        return self.configuration.fingerprint()

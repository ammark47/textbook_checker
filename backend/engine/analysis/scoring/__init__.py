"""Section burden scorers. Both always run; the configuration selects the headline score."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from engine.analysis.context import AnalysisContext


@dataclass(frozen=True, slots=True)
class ScoringOutput:
    section_scores: Mapping[int, float]
    concept_burden: Mapping[int, float]
    # Top contributing factors per section (concept names and values).
    contributing: Mapping[int, list[dict[str, Any]]] = field(default_factory=dict)
    # Additional per-section components (e.g. the baseline's normalized parts).
    components: Mapping[int, dict[str, float]] = field(default_factory=dict)

    @property
    def total(self) -> float:
        return float(sum(self.section_scores.values()))


class BurdenScorer(Protocol):
    name: str

    def score(self, context: AnalysisContext) -> ScoringOutput: ...

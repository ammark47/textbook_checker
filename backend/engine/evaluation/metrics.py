"""Rule-level evaluation against labelled fixtures.

Predicted findings are matched one-to-one to expected findings on (rule, concept, section),
greedily in descending evidence score. A rule is only scored on fixtures labelled for it
(``labelled_rules``; by default every rule), so unlabelled behaviour never counts as an error.
Metrics are computed only from actual runs; nothing here is estimated or hard-coded.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from engine.analysis.configuration import RULE_IDENTIFIERS
from engine.analysis.schemas import AnalysisResult, Finding
from engine.evaluation.fixtures import ExpectedFinding, SyntheticBook
from engine.ingestion.schemas import IngestedDocument

ALL_RULES = RULE_IDENTIFIERS


@dataclass(slots=True)
class RuleMetrics:
    true_positives: int = 0
    false_positives: int = 0
    false_negatives: int = 0

    @property
    def precision(self) -> float | None:
        predicted = self.true_positives + self.false_positives
        return self.true_positives / predicted if predicted else None

    @property
    def recall(self) -> float | None:
        expected = self.true_positives + self.false_negatives
        return self.true_positives / expected if expected else None

    @property
    def f1(self) -> float | None:
        precision, recall = self.precision, self.recall
        if precision is None or recall is None:
            return None
        if precision + recall == 0:
            return 0.0
        return 2 * precision * recall / (precision + recall)

    def add(self, other: RuleMetrics) -> None:
        self.true_positives += other.true_positives
        self.false_positives += other.false_positives
        self.false_negatives += other.false_negatives

    def to_dict(self) -> dict[str, Any]:
        def rounded(value: float | None) -> float | None:
            return None if value is None else round(value, 4)

        return {
            "true_positives": self.true_positives,
            "false_positives": self.false_positives,
            "false_negatives": self.false_negatives,
            "precision": rounded(self.precision),
            "recall": rounded(self.recall),
            "f1": rounded(self.f1),
        }


@dataclass(slots=True)
class FixtureOutcome:
    name: str
    labelled_rules: tuple[str, ...]
    matched: list[dict[str, Any]] = field(default_factory=list)
    false_positives: list[dict[str, Any]] = field(default_factory=list)
    false_negatives: list[dict[str, Any]] = field(default_factory=list)
    per_rule: dict[str, RuleMetrics] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "labelled_rules": list(self.labelled_rules),
            "matched": self.matched,
            "false_positives": self.false_positives,
            "false_negatives": self.false_negatives,
        }


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _concept_names(result: AnalysisResult, finding: Finding) -> set[str]:
    if finding.concept is None:
        return set()
    concept = result.concepts[finding.concept]
    return {
        name.lower() for name in (concept.normalized_name, concept.canonical_name, *concept.aliases)
    }


def _concept_matches(expected: str | None, names: set[str]) -> bool:
    if expected is None:
        return True
    wanted = " ".join(expected.lower().split())
    return wanted in names or wanted.rstrip("s") in names or f"{wanted}s" in names


def _section_matches(expected: str | None, document: IngestedDocument, index: int | None) -> bool:
    if expected is None:
        return True
    if index is None:
        return False
    section = document.sections[index]
    wanted = expected.strip().lower()
    return wanted in {section.number.lower(), section.heading.lower()} or _slug(wanted) == _slug(
        section.heading
    )


def score_fixture(
    book: SyntheticBook, document: IngestedDocument, result: AnalysisResult
) -> FixtureOutcome:
    labelled = book.labelled_rules or ALL_RULES
    outcome = FixtureOutcome(name=book.name, labelled_rules=tuple(labelled))
    for rule in labelled:
        outcome.per_rule[rule] = RuleMetrics()

    remaining: list[ExpectedFinding] = [e for e in book.expected_findings if e.rule in labelled]
    predicted = sorted(
        (f for f in result.findings if f.rule in labelled),
        key=lambda f: (-f.evidence_score, f.dedup_key),
    )
    for finding in predicted:
        names = _concept_names(result, finding)
        match = next(
            (
                expected
                for expected in remaining
                if expected.rule == finding.rule
                and _concept_matches(expected.concept, names)
                and _section_matches(expected.section, document, finding.section_index)
            ),
            None,
        )
        description = {
            "rule": finding.rule,
            "concept": result.concepts[finding.concept].normalized_name
            if finding.concept is not None
            else None,
            "section": document.sections[finding.section_index].heading
            if finding.section_index is not None
            else None,
            "evidence_score": finding.evidence_score,
            "title": finding.title,
        }
        if match is None:
            outcome.per_rule[finding.rule].false_positives += 1
            outcome.false_positives.append(description)
        else:
            remaining.remove(match)
            outcome.per_rule[finding.rule].true_positives += 1
            outcome.matched.append(description)
    for expected in remaining:
        outcome.per_rule[expected.rule].false_negatives += 1
        outcome.false_negatives.append(
            {"rule": expected.rule, "concept": expected.concept, "section": expected.section}
        )
    return outcome


def aggregate(outcomes: Iterable[FixtureOutcome]) -> tuple[dict[str, RuleMetrics], RuleMetrics]:
    per_rule: dict[str, RuleMetrics] = {}
    micro = RuleMetrics()
    for outcome in outcomes:
        for rule, metrics in outcome.per_rule.items():
            per_rule.setdefault(rule, RuleMetrics()).add(metrics)
            micro.add(metrics)
    return dict(sorted(per_rule.items())), micro


def compare(previous: Mapping[str, Any], current: Mapping[str, Any]) -> dict[str, Any]:
    """Difference in per-rule metrics between two saved evaluation reports."""
    differences: dict[str, Any] = {}
    rules: Sequence[str] = sorted(
        set(previous.get("per_rule", {})) | set(current.get("per_rule", {}))
    )
    for rule in rules:
        before = previous.get("per_rule", {}).get(rule, {})
        after = current.get("per_rule", {}).get(rule, {})
        differences[rule] = {
            metric: _delta(before.get(metric), after.get(metric))
            for metric in ("precision", "recall", "f1", "true_positives", "false_positives")
        }
    return {
        "previous_engine_version": previous.get("engine_version"),
        "current_engine_version": current.get("engine_version"),
        "per_rule": differences,
    }


def _delta(before: float | None, after: float | None) -> dict[str, float | None]:
    change = None if before is None or after is None else round(after - before, 4)
    return {"before": before, "after": after, "change": change}

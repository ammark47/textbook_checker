"""Diagnostic rules: each turns analysis evidence into reviewable editorial findings.

Rules are deterministic, respect ``assumed_knowledge``, and attach typed evidence that points
at text spans (block position + offsets) instead of copying document text.
"""

from collections.abc import Sequence
from typing import Protocol

from engine.analysis.context import AnalysisContext
from engine.analysis.schemas import Finding, Severity


class DiagnosticRule(Protocol):
    identifier: str
    version: str

    def evaluate(self, context: AnalysisContext) -> list[Finding]: ...


def clamp(value: float) -> float:
    return round(min(max(value, 0.0), 1.0), 4)


def severity_for(score: float) -> Severity:
    if score >= 0.75:
        return Severity.HIGH
    if score >= 0.5:
        return Severity.MEDIUM
    if score >= 0.25:
        return Severity.LOW
    return Severity.INFO


def default_rules() -> list[DiagnosticRule]:
    from engine.analysis.rules.back_reference import UnresolvedBackReferenceRule  # noqa: PLC0415
    from engine.analysis.rules.broken_reference import BrokenSectionReferenceRule  # noqa: PLC0415
    from engine.analysis.rules.concept_density import HighConceptDensityRule  # noqa: PLC0415
    from engine.analysis.rules.missing_explanation import MissingExplanationRule  # noqa: PLC0415
    from engine.analysis.rules.use_before_explanation import (  # noqa: PLC0415
        UseBeforeExplanationRule,
    )

    return [
        UseBeforeExplanationRule(),
        MissingExplanationRule(),
        BrokenSectionReferenceRule(),
        UnresolvedBackReferenceRule(),
        HighConceptDensityRule(),
    ]


def run_rules(
    context: AnalysisContext, rules: Sequence[DiagnosticRule] | None = None
) -> list[Finding]:
    """Run the enabled rules; return findings ordered by evidence score (strongest first)."""
    findings: list[Finding] = []
    limit = context.config.max_findings_per_rule
    enabled = set(context.config.enabled_rules)
    seen: set[str] = set()
    for rule in rules if rules is not None else default_rules():
        if rule.identifier not in enabled:
            continue
        produced = sorted(rule.evaluate(context), key=lambda f: (-f.evidence_score, f.dedup_key))
        for finding in produced[:limit]:
            if finding.dedup_key not in seen:
                seen.add(finding.dedup_key)
                findings.append(finding)
    findings.sort(key=lambda f: (-f.evidence_score, f.rule, f.dedup_key))
    return findings

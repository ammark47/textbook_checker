"""Satisfaction gates for automated analysis-quality loops.

These thresholds are intentionally conservative on *sample* reports (bundled books or
synthetic benchmark output). Fixture evaluation is scored separately: recall on labelled
synthetic books must stay at 1.0; precision FP counts are informational only.

Coordinator loop (see ``python -m engine quality-check --help``):

1. ``micro.recall == 1.0`` on ``engine evaluate`` (labelled fixtures).
2. No denylisted concept names among the top-N ``MISSING_EXPLANATION`` findings.
3. At most ``max_high_severity_missing_top_n`` HIGH-severity missing-explanation flags
   among those same top-N rows (flags come from ``engine diagnose`` heuristics).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

GateStatus = Literal["pass", "fail"]


@dataclass(frozen=True, slots=True)
class QualityGates:
    """Configurable pass/fail thresholds documented for CI and coordinator loops."""

    # Labelled synthetic fixtures: any false negative fails the loop.
    require_fixture_recall: float = 1.0
    require_missing_explanation_recall: float | None = 1.0

    # Sample / walkthrough JSON: inspect ranked MISSING_EXPLANATION only.
    missing_explanation_top_n: int = 20
    max_denylist_hits_in_top_missing: int = 0
    max_high_severity_flags_in_top_missing: int = 2

    def to_dict(self) -> dict[str, Any]:
        return {
            "require_fixture_recall": self.require_fixture_recall,
            "require_missing_explanation_recall": self.require_missing_explanation_recall,
            "missing_explanation_top_n": self.missing_explanation_top_n,
            "max_denylist_hits_in_top_missing": self.max_denylist_hits_in_top_missing,
            "max_high_severity_flags_in_top_missing": self.max_high_severity_flags_in_top_missing,
        }


@dataclass(slots=True)
class GateCheck:
    name: str
    status: GateStatus
    detail: str
    measured: Any = None
    expected: Any = None


@dataclass(slots=True)
class GateReport:
    passed: bool
    checks: list[GateCheck] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "checks": [
                {
                    "name": check.name,
                    "status": check.status,
                    "detail": check.detail,
                    "measured": check.measured,
                    "expected": check.expected,
                }
                for check in self.checks
            ],
        }


def _recall(metrics: dict[str, Any]) -> float | None:
    value = metrics.get("recall")
    return None if value is None else float(value)


def check_gates(
    *,
    evaluation: dict[str, Any] | None,
    diagnoses: list[dict[str, Any]],
    gates: QualityGates | None = None,
) -> GateReport:
    """Evaluate documented gates from evaluate + diagnose outputs."""
    gates = gates or QualityGates()
    checks: list[GateCheck] = []

    if evaluation is not None:
        micro_recall = _recall(evaluation.get("micro", {}))
        ok = micro_recall is not None and micro_recall >= gates.require_fixture_recall
        checks.append(
            GateCheck(
                name="fixture_micro_recall",
                status="pass" if ok else "fail",
                detail="Synthetic fixture micro-averaged recall.",
                measured=micro_recall,
                expected=f">= {gates.require_fixture_recall}",
            )
        )
        if gates.require_missing_explanation_recall is not None:
            rule = evaluation.get("per_rule", {}).get("MISSING_EXPLANATION", {})
            me_recall = _recall(rule)
            ok_me = me_recall is not None and me_recall >= gates.require_missing_explanation_recall
            checks.append(
                GateCheck(
                    name="fixture_missing_explanation_recall",
                    status="pass" if ok_me else "fail",
                    detail="MISSING_EXPLANATION recall on labelled fixtures.",
                    measured=me_recall,
                    expected=f">= {gates.require_missing_explanation_recall}",
                )
            )

    for diagnosis in diagnoses:
        label = diagnosis.get("label") or diagnosis.get("source") or "sample"
        sample = diagnosis.get("missing_explanation_top", {})
        deny = int(sample.get("denylist_hits", 0))
        ok_deny = deny <= gates.max_denylist_hits_in_top_missing
        checks.append(
            GateCheck(
                name=f"{label}_denylist_top_missing",
                status="pass" if ok_deny else "fail",
                detail=(
                    f"Denylist pattern hits in top {gates.missing_explanation_top_n} "
                    "MISSING_EXPLANATION findings."
                ),
                measured=deny,
                expected=f"<= {gates.max_denylist_hits_in_top_missing}",
            )
        )
        high_flags = int(sample.get("high_severity_flags", 0))
        ok_high = high_flags <= gates.max_high_severity_flags_in_top_missing
        checks.append(
            GateCheck(
                name=f"{label}_high_severity_flags_top_missing",
                status="pass" if ok_high else "fail",
                detail="HIGH-severity heuristic flags among top MISSING_EXPLANATION.",
                measured=high_flags,
                expected=f"<= {gates.max_high_severity_flags_in_top_missing}",
            )
        )

    passed = all(check.status == "pass" for check in checks)
    return GateReport(passed=passed, checks=checks)

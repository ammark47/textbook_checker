"""Satisfaction gates for automated analysis-quality loops.

Threshold reference (override via ``QualityGates`` / CLI flags):

+------------------------------+---------+------------------------------------------+
| Gate                         | Default | Meaning                                  |
+------------------------------+---------+------------------------------------------+
| fixture_micro_recall         | 1.0     | Labelled synthetic fixtures: no false   |
|                              |         | negatives on any scored rule.            |
| fixture_missing_explanation_ | 1.0     | Same for MISSING_EXPLANATION only.       |
| recall                       |         |                                          |
| fixture_missing_explanation_ | 0       | No tolerated false positives on         |
| false_positives              |         | MISSING_EXPLANATION in fixtures.         |
| sample_*_denylist_top_       | 0       | Denylist substring hits in top-N missing |
| missing                      |         | rows (geographic/publisher boilerplate). |
| sample_*_suspect_top_missing | 0       | Top-N rows with denylist, proper-name,   |
|                              |         | heading-echo, or familiar-general-       |
|                              |         | English diagnose patterns.               |
| sample_*_high_severity_flags | 2       | HIGH severity rows that still match any  |
| _top_missing                 |         | diagnose pattern (likely false positives).|
| sample_*_benchmark_topic_    | 0       | Top-N rows whose concept ends with the   |
| filler_suffix                |         | benchmark filler artifact `` reward``.    |
| sample_*_curriculum_topics_  | 0       | Benchmark chapter themes still missing in|
| top_missing                  |         | top-N (generator should define each).    |
| sample_*_high_severity_      | 0       | HIGH severity rows in top-N missing list.|
| missing_rows                 |         |                                          |
+------------------------------+---------+------------------------------------------+
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from engine.quality.expectations import check_sample_expectations, expectations_for_label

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
    max_suspect_patterns_in_top_missing: int = 0
    max_high_severity_flags_in_top_missing: int = 2
    max_missing_explanation_false_positives: int = 0
    max_benchmark_topic_filler_in_top_missing: int = 0
    benchmark_topic_filler_suffix: str = " reward"
    max_curriculum_topic_hits_in_top_missing: int = 0
    max_high_severity_missing_rows_in_top_missing: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "require_fixture_recall": self.require_fixture_recall,
            "require_missing_explanation_recall": self.require_missing_explanation_recall,
            "missing_explanation_top_n": self.missing_explanation_top_n,
            "max_denylist_hits_in_top_missing": self.max_denylist_hits_in_top_missing,
            "max_suspect_patterns_in_top_missing": self.max_suspect_patterns_in_top_missing,
            "max_high_severity_flags_in_top_missing": self.max_high_severity_flags_in_top_missing,
            "max_missing_explanation_false_positives": self.max_missing_explanation_false_positives,
            "max_benchmark_topic_filler_in_top_missing": (
                self.max_benchmark_topic_filler_in_top_missing
            ),
            "benchmark_topic_filler_suffix": self.benchmark_topic_filler_suffix,
            "max_curriculum_topic_hits_in_top_missing": (
                self.max_curriculum_topic_hits_in_top_missing
            ),
            "max_high_severity_missing_rows_in_top_missing": (
                self.max_high_severity_missing_rows_in_top_missing
            ),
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
            me_fp = int(rule.get("false_positives", 0))
            ok_fp = me_fp <= gates.max_missing_explanation_false_positives
            checks.append(
                GateCheck(
                    name="fixture_missing_explanation_false_positives",
                    status="pass" if ok_fp else "fail",
                    detail="Tolerated MISSING_EXPLANATION false positives on labelled fixtures.",
                    measured=me_fp,
                    expected=f"<= {gates.max_missing_explanation_false_positives}",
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
        suspect = int(sample.get("suspect_pattern_hits", 0))
        ok_suspect = suspect <= gates.max_suspect_patterns_in_top_missing
        checks.append(
            GateCheck(
                name=f"{label}_suspect_top_missing",
                status="pass" if ok_suspect else "fail",
                detail=(
                    f"Obvious false-positive patterns in top {gates.missing_explanation_top_n} "
                    "MISSING_EXPLANATION rows (denylist, proper name, heading echo)."
                ),
                measured=suspect,
                expected=f"<= {gates.max_suspect_patterns_in_top_missing}",
            )
        )
        filler_hits = int(sample.get("benchmark_topic_filler_hits", 0))
        ok_filler = filler_hits <= gates.max_benchmark_topic_filler_in_top_missing
        checks.append(
            GateCheck(
                name=f"{label}_benchmark_topic_filler_top_missing",
                status="pass" if ok_filler else "fail",
                detail="Benchmark template filler concepts in top MISSING_EXPLANATION.",
                measured=filler_hits,
                expected=f"<= {gates.max_benchmark_topic_filler_in_top_missing}",
            )
        )
        curriculum = int(sample.get("curriculum_topic_hits", 0))
        ok_curriculum = curriculum <= gates.max_curriculum_topic_hits_in_top_missing
        checks.append(
            GateCheck(
                name=f"{label}_curriculum_topics_top_missing",
                status="pass" if ok_curriculum else "fail",
                detail="Benchmark curriculum theme names in top MISSING_EXPLANATION.",
                measured=curriculum,
                expected=f"<= {gates.max_curriculum_topic_hits_in_top_missing}",
            )
        )
        high_missing = int(sample.get("high_severity_missing_rows", 0))
        spec = expectations_for_label(label if isinstance(label, str) else None)
        max_high_missing = gates.max_high_severity_missing_rows_in_top_missing
        if spec and "max_high_severity_missing_rows_in_top" in spec:
            max_high_missing = int(spec["max_high_severity_missing_rows_in_top"])
        ok_high_missing = high_missing <= max_high_missing
        checks.append(
            GateCheck(
                name=f"{label}_high_severity_missing_rows_top_missing",
                status="pass" if ok_high_missing else "fail",
                detail=f"HIGH-severity rows in top {gates.missing_explanation_top_n} missing list.",
                measured=high_missing,
                expected=f"<= {max_high_missing}",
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

        use_sample = diagnosis.get("use_before_explanation_top", {})
        use_suspect = int(use_sample.get("suspect_pattern_hits", 0))
        ok_use_suspect = use_suspect <= gates.max_suspect_patterns_in_top_missing
        checks.append(
            GateCheck(
                name=f"{label}_suspect_top_use_before",
                status="pass" if ok_use_suspect else "fail",
                detail=(
                    "Obvious false-positive patterns in top USE_BEFORE_EXPLANATION rows "
                    "(denylist, proper name, heading echo, familiar English)."
                ),
                measured=use_suspect,
                expected=f"<= {gates.max_suspect_patterns_in_top_missing}",
            )
        )

        for gate_name, ok, detail, measured, expected in check_sample_expectations(diagnosis):
            checks.append(
                GateCheck(
                    name=gate_name,
                    status="pass" if ok else "fail",
                    detail=detail,
                    measured=measured,
                    expected=expected,
                )
            )

    passed = all(check.status == "pass" for check in checks)
    return GateReport(passed=passed, checks=checks)

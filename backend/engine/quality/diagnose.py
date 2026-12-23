"""Heuristic false-positive detection on serialized analysis reports."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any, Literal

from engine.analysis.concepts import (
    _boilerplate,
    is_familiar_general_english,
    join_words,
    rarest_word_zipf,
)
from engine.analysis.configuration import AnalysisConfiguration
from engine.analysis.schemas import Severity

FixCategory = Literal["minor", "holistic", "research"]

_PATTERN_TYPES = (
    "denylist_pattern",
    "boilerplate_term",
    "proper_name_phrase",
    "common_unigram",
    "heading_echo",
    "familiar_general_english",
)

_TITLE_QUOTED = re.compile(r"\u201c([^\u201d]+)\u201d")
_MULTI_CAP_WORDS = re.compile(r"^[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+$")


@cache
def _denylist_substrings() -> tuple[str, ...]:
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


@cache
def _boilerplate_terms() -> frozenset[str]:
    exact, _heads = _boilerplate()
    return exact


@cache
def _benchmark_curriculum_topics() -> frozenset[str]:
    text = (
        resources.files("engine.resources")
        .joinpath("benchmark_curriculum_topics.txt")
        .read_text(encoding="utf-8")
    )
    return frozenset(
        line.strip().lower()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    )


def _concept_name(finding: dict[str, Any]) -> str | None:
    concept = finding.get("concept")
    if isinstance(concept, str) and concept.strip():
        return concept.strip()
    return _display_name(finding)


def _display_name(finding: dict[str, Any]) -> str | None:
    title = finding.get("title") or ""
    match = _TITLE_QUOTED.search(title)
    if match:
        return match.group(1).strip()
    return None


def _normalized_key(name: str) -> str:
    return join_words(name.lower().split())


def _is_proper_name_phrase(display_name: str) -> bool:
    return bool(_MULTI_CAP_WORDS.match(display_name.strip()))


def _heading_echo(name: str, section: dict[str, Any] | None) -> bool:
    if not section:
        return False
    heading = (section.get("heading") or "").strip()
    if not heading or len(heading.split()) > 12:
        return False
    name_l = name.lower()
    heading_l = heading.lower()
    normalized = _normalized_key(name)
    if name_l == heading_l:
        return True
    tokens = name_l.split()
    zipf = rarest_word_zipf(normalized)
    if len(tokens) >= 2 and zipf < 4.0:
        # Multi-word macro phrases that share a section title are still vocabulary.
        return False
    if len(tokens) >= 2 and zipf >= 4.0:
        # Technical phrases named in a long section title ("Living Wages and Minimum Wages")
        # are not apparatus echo unless the heading is essentially only the term.
        return name_l == heading_l
    return len(tokens) >= 2 and all(token in heading_l for token in tokens)


def _flag_patterns(
    finding: dict[str, Any],
    *,
    config: dict[str, Any],
) -> tuple[tuple[str, str], ...]:
    name = _concept_name(finding)
    if not name:
        return ()
    normalized = _normalized_key(name)
    flags: list[tuple[str, str]] = []

    if finding.get("rule") == "MISSING_EXPLANATION":
        for substring in _denylist_substrings():
            if substring in normalized:
                flags.append(("denylist_pattern", substring))
                break

    if normalized in _boilerplate_terms():
        flags.append(("boilerplate_term", normalized))

    display = _display_name(finding) or name
    if _is_proper_name_phrase(display):
        flags.append(("proper_name_phrase", display))

    words = normalized.replace("-", " ").split()
    diagnostic_zipf = float(config.get("diagnostic_unigram_zipf", 3.5))
    missing_unigram_zipf = float(config.get("missing_unigram_zipf", 4.0))
    if len(words) == 1:
        zipf = rarest_word_zipf(normalized)
        if zipf >= min(diagnostic_zipf, missing_unigram_zipf):
            flags.append(("common_unigram", f"zipf={zipf:.2f}"))

    if finding.get("rule") == "MISSING_EXPLANATION" and _heading_echo(name, finding.get("section")):
        flags.append(("heading_echo", (finding.get("section") or {}).get("heading", "")))

    analysis = AnalysisConfiguration.from_dict(config)
    if finding.get("rule") == "MISSING_EXPLANATION" and is_familiar_general_english(
        normalized, analysis
    ):
        flags.append(("familiar_general_english", normalized))

    return tuple(flags)


def _suggested_fix(patterns: tuple[tuple[str, str], ...]) -> FixCategory:
    kinds = {kind for kind, _ in patterns}
    if not kinds:
        return "minor"
    minor_only = frozenset(
        {"denylist_pattern", "boilerplate_term", "heading_echo", "familiar_general_english"}
    )
    if kinds <= minor_only:
        return "minor"
    if "proper_name_phrase" in kinds or "common_unigram" in kinds:
        return "holistic"
    return "research"


def _severity_rank(severity: str) -> int:
    try:
        return [s.value for s in Severity].index(severity)
    except ValueError:
        return 0


@dataclass(frozen=True, slots=True)
class FlaggedFinding:
    index: int
    rule: str
    severity: str
    evidence_score: float
    concept: str | None
    title: str
    patterns: tuple[tuple[str, str], ...]
    suggested_fix: FixCategory

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "rule": self.rule,
            "severity": self.severity,
            "evidence_score": self.evidence_score,
            "concept": self.concept,
            "title": self.title,
            "patterns": [{"kind": kind, "detail": detail} for kind, detail in self.patterns],
            "suggested_fix": self.suggested_fix,
        }


def _ranked_rule_findings(
    findings: list[dict[str, Any]],
    rule: str,
    *,
    limit: int,
    config: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Build top rows and aggregate counts for one rule's ranked findings."""
    subset = [f for f in findings if f.get("rule") == rule]
    subset.sort(key=lambda f: float(f.get("evidence_score") or 0.0), reverse=True)
    top = subset[:limit]

    denylist_hits = 0
    suspect_pattern_hits = 0
    benchmark_topic_filler_hits = 0
    curriculum_topic_hits = 0
    high_severity_rows = 0
    high_severity_flags = 0
    _suspect_kinds = frozenset(
        {"denylist_pattern", "proper_name_phrase", "heading_echo", "familiar_general_english"}
    )
    if rule == "USE_BEFORE_EXPLANATION":
        _suspect_kinds = frozenset(
            {"denylist_pattern", "proper_name_phrase", "heading_echo"}
        )
    top_rows: list[dict[str, Any]] = []
    for finding in top:
        patterns = _flag_patterns(finding, config=config)
        pattern_kinds = {kind for kind, _ in patterns}
        if "denylist_pattern" in pattern_kinds:
            denylist_hits += 1
        if pattern_kinds & _suspect_kinds:
            suspect_pattern_hits += 1
        concept_name = (_concept_name(finding) or "").lower()
        if concept_name.endswith(" reward"):
            benchmark_topic_filler_hits += 1
        if concept_name in _benchmark_curriculum_topics():
            curriculum_topic_hits += 1
        if str(finding.get("severity")) == Severity.HIGH.value:
            high_severity_rows += 1
        if str(finding.get("severity")) == Severity.HIGH.value and bool(patterns):
            high_severity_flags += 1
        top_rows.append(
            {
                "concept": _concept_name(finding),
                "severity": finding.get("severity"),
                "evidence_score": finding.get("evidence_score"),
                "patterns": [kind for kind, _ in patterns],
                "section": (finding.get("section") or {}).get("heading"),
            }
        )

    counts = {
        "denylist_hits": denylist_hits,
        "suspect_pattern_hits": suspect_pattern_hits,
        "benchmark_topic_filler_hits": benchmark_topic_filler_hits,
        "curriculum_topic_hits": curriculum_topic_hits,
        "high_severity_missing_rows": high_severity_rows,
        "high_severity_flags": high_severity_flags,
    }
    return top_rows, counts


def diagnose_report(
    report: dict[str, Any],
    *,
    label: str | None = None,
    missing_explanation_top_n: int = 20,
    use_before_explanation_top_n: int = 15,
) -> dict[str, Any]:
    """Return a machine-readable diagnosis for one analysis JSON document."""
    findings = list(report.get("findings") or [])
    config = dict(report.get("configuration") or {})

    flagged: list[FlaggedFinding] = []
    severity_counts: dict[str, int] = {level.value: 0 for level in Severity}
    pattern_counts: dict[str, int] = dict.fromkeys(_PATTERN_TYPES, 0)

    for index, finding in enumerate(findings):
        severity = str(finding.get("severity") or Severity.INFO.value)
        if severity in severity_counts:
            severity_counts[severity] += 1
        patterns = _flag_patterns(finding, config=config)
        if not patterns:
            continue
        for kind, _detail in patterns:
            pattern_counts[kind] = pattern_counts.get(kind, 0) + 1
        flagged.append(
            FlaggedFinding(
                index=index,
                rule=str(finding.get("rule") or ""),
                severity=severity,
                evidence_score=float(finding.get("evidence_score") or 0.0),
                concept=_concept_name(finding),
                title=str(finding.get("title") or ""),
                patterns=patterns,
                suggested_fix=_suggested_fix(patterns),
            )
        )

    top_rows, missing_counts = _ranked_rule_findings(
        findings,
        "MISSING_EXPLANATION",
        limit=missing_explanation_top_n,
        config=config,
    )
    use_rows, use_counts = _ranked_rule_findings(
        findings,
        "USE_BEFORE_EXPLANATION",
        limit=use_before_explanation_top_n,
        config=config,
    )

    offenders = sorted(
        flagged,
        key=lambda row: (-_severity_rank(row.severity), -row.evidence_score),
    )[:25]

    fix_counts: dict[str, int] = {"minor": 0, "holistic": 0, "research": 0}
    for item in flagged:
        fix_counts[item.suggested_fix] += 1

    return {
        "label": label,
        "engine_version": report.get("engine_version"),
        "document_title": (report.get("document") or {}).get("title"),
        "summary": {
            "findings": len(findings),
            "flagged_findings": len(flagged),
            "severity_counts": severity_counts,
            "pattern_counts": pattern_counts,
            "suggested_fix_counts": fix_counts,
        },
        "missing_explanation_top": {
            "limit": missing_explanation_top_n,
            **missing_counts,
            "rows": top_rows,
        },
        "use_before_explanation_top": {
            "limit": use_before_explanation_top_n,
            **use_counts,
            "rows": use_rows,
        },
        "top_offenders": [item.to_dict() for item in offenders],
        "flags": [item.to_dict() for item in flagged],
    }

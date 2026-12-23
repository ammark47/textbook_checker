"""Author-readiness expectations for bundled sample analysis labels."""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from typing import Any


@cache
def _expectations_by_label() -> dict[str, dict[str, Any]]:
    raw = (
        resources.files("engine.resources")
        .joinpath("quality_sample_expectations.json")
        .read_text(encoding="utf-8")
    )
    data = json.loads(raw)
    if not isinstance(data, dict):
        return {}
    return {str(key): dict(value) for key, value in data.items() if isinstance(value, dict)}


def expectations_for_label(label: str | None) -> dict[str, Any] | None:
    if not label:
        return None
    return _expectations_by_label().get(label)


def _concept_names(rows: list[dict[str, Any]]) -> list[str]:
    names: list[str] = []
    for row in rows:
        concept = row.get("concept")
        if isinstance(concept, str) and concept.strip():
            names.append(concept.strip().lower())
    return names


def check_sample_expectations(
    diagnosis: dict[str, Any],
) -> list[tuple[str, bool, str, Any, Any]]:
    """Return gate tuples (name, ok, detail, measured, expected) for one diagnosis."""
    label = diagnosis.get("label")
    spec = expectations_for_label(label if isinstance(label, str) else None)
    if not spec:
        return []

    missing_top = diagnosis.get("missing_explanation_top") or {}
    missing_rows = list(missing_top.get("rows") or [])
    use_top = diagnosis.get("use_before_explanation_top") or {}
    use_rows = list(use_top.get("rows") or [])

    checks: list[tuple[str, bool, str, Any, Any]] = []
    prefix = str(label)

    min_missing = int(spec.get("min_missing_explanation_in_top", 0))
    if min_missing:
        measured = len(missing_rows)
        ok = measured >= min_missing
        checks.append(
            (
                f"{prefix}_min_missing_rows_top",
                ok,
                "Minimum MISSING_EXPLANATION rows in ranked top list.",
                measured,
                f">= {min_missing}",
            )
        )

    required_missing = [str(c).lower() for c in spec.get("required_missing_concepts") or []]
    if required_missing:
        present = set(_concept_names(missing_rows))
        missing_required = [c for c in required_missing if c not in present]
        ok = not missing_required
        checks.append(
            (
                f"{prefix}_required_missing_concepts",
                ok,
                "Expected diagnostic concepts appear in top MISSING_EXPLANATION list.",
                sorted(present),
                required_missing,
            )
        )

    rank_pairs = spec.get("missing_rank_pairs") or []
    if rank_pairs:
        names = _concept_names(missing_rows)
        rank_failures: list[str] = []
        for pair in rank_pairs:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                continue
            higher, lower = str(pair[0]).lower(), str(pair[1]).lower()
            if higher not in names or lower not in names:
                continue
            if names.index(higher) > names.index(lower):
                rank_failures.append(f"{higher}>{lower}")
        ok = not rank_failures
        checks.append(
            (
                f"{prefix}_missing_rank_order",
                ok,
                "Core macro gaps must rank above secondary macro-adjacent phrases.",
                rank_failures or names[:8],
                "core before secondary pairs",
            )
        )

    forbidden_missing = [str(s).lower() for s in spec.get("forbidden_missing_substrings") or []]
    if forbidden_missing:
        hits = [
            name
            for name in _concept_names(missing_rows)
            if any(sub in name for sub in forbidden_missing)
        ]
        ok = not hits
        checks.append(
            (
                f"{prefix}_forbidden_missing_noise",
                ok,
                "Familiar or geographic phrases must not rank as missing explanations.",
                hits,
                f"none of {forbidden_missing}",
            )
        )

    min_use = int(spec.get("min_use_before_explanation_in_top", 0))
    if min_use:
        measured = len(use_rows)
        ok = measured >= min_use
        checks.append(
            (
                f"{prefix}_min_use_before_rows_top",
                ok,
                "Minimum USE_BEFORE_EXPLANATION rows in ranked top list.",
                measured,
                f">= {min_use}",
            )
        )

    required_use = [str(c).lower() for c in spec.get("required_use_before_concepts") or []]
    if required_use:
        present = set(_concept_names(use_rows))
        missing_required = [c for c in required_use if c not in present]
        ok = not missing_required
        checks.append(
            (
                f"{prefix}_required_use_before_concepts",
                ok,
                "Expected concepts appear in top USE_BEFORE_EXPLANATION list.",
                sorted(present),
                required_use,
            )
        )

    forbidden_use = [str(s).lower() for s in spec.get("forbidden_use_before_substrings") or []]
    if forbidden_use:
        hits = [
            name
            for name in _concept_names(use_rows)
            if any(sub in name for sub in forbidden_use)
        ]
        ok = not hits
        checks.append(
            (
                f"{prefix}_forbidden_use_before_noise",
                ok,
                "Familiar phrases must not rank as use-before-explanation.",
                hits,
                f"none of {forbidden_use}",
            )
        )

    return checks

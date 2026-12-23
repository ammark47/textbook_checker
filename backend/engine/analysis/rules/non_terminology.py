"""Shared filters for concepts that should not surface as comprehension findings."""

from __future__ import annotations

import re
from functools import cache
from importlib import resources

from engine.analysis.concepts import join_words

_PROPER_NAME_PHRASE = re.compile(r"^[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+$")
_TRUNCATED_BUREAU = re.compile(r"^bureau of [a-z]+$")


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


def should_skip_terminology_finding(concept_name: str, normalized_name: str) -> bool:
    """Publisher boilerplate, places, truncated names, and similar non-terms."""
    if _PROPER_NAME_PHRASE.match(concept_name.strip()):
        return True
    normalized = normalized_name.lower()
    if any(substring in normalized for substring in _quality_denylist_substrings()):
        return True
    if _TRUNCATED_BUREAU.match(normalized):
        return True
    return False
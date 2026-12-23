"""Book-internal termhood: author signals, repetition, dispersion, and C-value.

A candidate is diagnostic when the book marks it (glossary, definition, or an index entry that
also appears in teaching text), or when it is a repeated multi-word term with sufficient
C-value, or when it is a rare unigram repeated across teaching sections. Section headings
collect candidates but do not bypass concept filters; proper-name spans (places and
institutions) are skipped for frequency and termhood. Emphasis collects a candidate; it does
not by itself make a diagnostic concept. General-English Zipf is a weak prior for unigrams
and for multi-word phrases without an author signal.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from engine.analysis.annotation import AnnotatedDocument, Token
from engine.analysis.concepts import is_familiar_general_english, is_name_span, rarest_word_zipf
from engine.analysis.configuration import AnalysisConfiguration
from engine.analysis.context import is_teaching_section
from engine.ingestion.schemas import BlockKind

AUTHOR_SIGNALS = frozenset({"glossary", "definition", "index"})
_APPARATUS_KINDS = frozenset({BlockKind.GLOSSARY_ENTRY, BlockKind.INDEX_ENTRY, BlockKind.HEADING})


@dataclass(frozen=True, slots=True)
class Termhood:
    diagnostic: bool
    c_value: float
    frequency: int
    teaching_sections: int
    example_only: bool
    author_signal: bool


def c_value(length: int, frequency: int, longer_frequencies: Sequence[int]) -> float:
    """Frantzi C-value. Unigrams score 0 because log2(1) = 0."""
    if length <= 1 or frequency <= 0:
        return 0.0
    weight = math.log2(length)
    if not longer_frequencies:
        return weight * frequency
    nested = sum(longer_frequencies) / len(longer_frequencies)
    return weight * (frequency - nested)


def _token_keys(token: Token) -> tuple[str, ...]:
    if token.lemma != token.lower:
        return (token.lower, token.lemma)
    return (token.lower,)


def sequence_count(
    tokens: Sequence[Token], words: Sequence[str], *, skip_name_spans: bool = False
) -> int:
    """Count non-overlapping occurrences of a concept key in a token sequence."""
    if not words:
        return 0
    width = len(words)
    count = 0
    index = 0
    limit = len(tokens)
    while index + width <= limit:
        matched = True
        for offset, word in enumerate(words):
            token = tokens[index + offset]
            keys = _token_keys(token) if offset == width - 1 else (token.lower,)
            if word not in keys:
                matched = False
                break
        if matched:
            span = tokens[index : index + width]
            if skip_name_spans and is_name_span(span):
                index += 1
                continue
            count += 1
            index += width
        else:
            index += 1
    return count


def _contains(longer: Sequence[str], shorter: Sequence[str]) -> bool:
    if len(longer) <= len(shorter):
        return False
    width = len(shorter)
    return any(
        tuple(longer[start : start + width]) == tuple(shorter)
        for start in range(len(longer) - width + 1)
    )


def measure_termhood(
    annotated: AnnotatedDocument,
    candidates: Sequence[tuple[tuple[str, ...], frozenset[str]]],
    config: AnalysisConfiguration,
) -> dict[str, Termhood]:
    """Score each candidate key from teaching-text frequency and author signals."""
    teaching = {
        section.index for section in annotated.document.sections if is_teaching_section(section)
    }
    frequencies: dict[tuple[str, ...], int] = defaultdict(int)
    sections: dict[tuple[str, ...], set[int]] = defaultdict(set)
    example_hits: dict[tuple[str, ...], int] = defaultdict(int)
    body_hits: dict[tuple[str, ...], int] = defaultdict(int)

    keys = [words for words, _sources in candidates]
    for block in annotated.blocks:
        if block.block.kind in {BlockKind.GLOSSARY_ENTRY, BlockKind.INDEX_ENTRY}:
            continue
        in_teaching = block.block.section_index in teaching
        example = block.block.kind == BlockKind.EXAMPLE
        for words in keys:
            found = sequence_count(block.tokens, words, skip_name_spans=True)
            if not found:
                continue
            frequencies[words] += found
            if in_teaching and block.block.kind not in _APPARATUS_KINDS:
                sections[words].add(block.block.section_index)
                if example:
                    example_hits[words] += found
                else:
                    body_hits[words] += found
            elif in_teaching and block.block.kind == BlockKind.HEADING:
                sections[words].add(block.block.section_index)
                body_hits[words] += found

    scored: dict[str, Termhood] = {}
    for words, sources in candidates:
        key = " ".join(words).replace(" - ", "-")
        frequency = frequencies[words]
        parents = [
            frequencies[other]
            for other, _ in candidates
            if _contains(other, words) and frequencies[other]
        ]
        value = c_value(len([word for word in words if word != "-"]), frequency, parents)
        # An index locator is evidence of termhood, not automatic diagnostic membership.
        author = bool(sources & {"glossary", "definition"})
        example_only = body_hits[words] == 0 and example_hits[words] > 0
        teaching_sections = len(sections[words])
        diagnostic = _is_diagnostic(
            words,
            key,
            author=author,
            c_value=value,
            frequency=frequency,
            teaching_sections=teaching_sections,
            example_only=example_only,
            config=config,
        )
        scored[key] = Termhood(
            diagnostic=diagnostic,
            c_value=round(value, 4),
            frequency=frequency,
            teaching_sections=teaching_sections,
            example_only=example_only,
            author_signal=author,
        )
    return scored


def _is_diagnostic(
    words: tuple[str, ...],
    key: str,
    *,
    author: bool,
    c_value: float,
    frequency: int,
    teaching_sections: int,
    example_only: bool,
    config: AnalysisConfiguration,
) -> bool:
    if author:
        return True
    if example_only:
        return False
    content = [word for word in words if word != "-"]
    if len(content) >= 2:
        if not author and is_familiar_general_english(key, config):
            return False
        return frequency >= config.minimum_concept_frequency and c_value >= config.min_term_c_value
    if teaching_sections < 2 or frequency < config.minimum_concept_frequency:
        return False
    if is_familiar_general_english(key, config):
        return False
    return rarest_word_zipf(key) < config.diagnostic_unigram_zipf

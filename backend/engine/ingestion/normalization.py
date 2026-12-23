"""Text normalization with an explicit mapping back to the original extracted text.

Normalization (whitespace collapsing, de-hyphenation across line breaks, ligature and quote
replacement, and repair of glued PDF tokens) changes character offsets. All analysis offsets
refer to the *normalized* text; ``NormalizedText.segments`` records
``(normalized_start, original_start, length)`` runs so any normalized span can be located in
the original passage. Inserted repair spaces map to the adjacent original character.
"""

import bisect
import re
import unicodedata
from dataclasses import dataclass

_REPLACEMENTS: dict[str, str] = {
    "\u2018": "'",
    "\u2019": "'",
    "\u201a": "'",
    "\u201b": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u201e": '"',
    "\u2032": "'",
    "\u2212": "-",  # minus sign
    "\u2010": "-",  # hyphen
    "\u2011": "-",  # non-breaking hyphen
    "\u2026": "...",
}
_REMOVED = frozenset({"\u00ad", "\u200b", "\u200c", "\u200d", "\ufeff"})
_HYPHENS = frozenset({"-", "\u2010", "\u00ad"})
# Leftover PDF glue that tighter word extraction does not always split.
_GLUED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\)(?=[A-Za-z])"),
    re.compile(r"(?<=[A-Za-z])(?=\(https?://)", re.I),
    re.compile(r"(?i)\b(?:in|as|see)(?=figures?\b)"),
    re.compile(r"(?i)\bfigures?(?=\d)"),
    re.compile(r"(?i)\b(?:chapter|appendix|unit|part|section)(?=\d)"),
    re.compile(r"(?<=\d\.\d)(?=[A-Za-z])"),
)


def _is_compatibility_form(char: str) -> bool:
    code = ord(char)
    # Alphabetic presentation forms (ligatures) and half/full-width forms.
    return 0xFB00 <= code <= 0xFB4F or 0xFF00 <= code <= 0xFFEF


def _replacement(char: str) -> str:
    if char in _REPLACEMENTS:
        return _REPLACEMENTS[char]
    if _is_compatibility_form(char):
        return unicodedata.normalize("NFKC", char)
    return char


@dataclass(frozen=True, slots=True)
class NormalizedText:
    text: str
    segments: tuple[tuple[int, int, int], ...]

    def to_original(self, offset: int) -> int:
        """Map a normalized offset to the corresponding original offset."""
        if not self.segments:
            return 0
        starts = [segment[0] for segment in self.segments]
        index = max(bisect.bisect_right(starts, offset) - 1, 0)
        normalized_start, original_start, length = self.segments[index]
        return original_start + min(offset - normalized_start, max(length - 1, 0))

    def original_span(self, start: int, end: int) -> tuple[int, int]:
        """Map a normalized half-open span to an original half-open span."""
        if end <= start:
            original = self.to_original(start)
            return original, original
        return self.to_original(start), self.to_original(end - 1) + 1

    def to_normalized(self, original_offset: int) -> int | None:
        """Map an original offset to a normalized offset, or None if it was removed."""
        for normalized_start, original_start, length in self.segments:
            if original_start <= original_offset < original_start + length:
                return normalized_start + (original_offset - original_start)
        later = [
            normalized_start
            for normalized_start, original_start, _length in self.segments
            if original_start > original_offset
        ]
        return min(later) if later else (len(self.text) if self.text else None)

    def normalized_span(self, start: int, end: int) -> tuple[int, int] | None:
        """Map an original half-open span onto normalized offsets."""
        if end <= start or not self.text:
            return None
        mapped_start = self.to_normalized(start)
        mapped_end = self.to_normalized(end - 1)
        if mapped_start is None or mapped_end is None:
            return None
        return mapped_start, min(mapped_end + 1, len(self.text))


def _is_line_break_hyphenation(text: str, index: int) -> bool:
    """True for ``word-\\nword`` where both sides are lowercase letters."""
    if text[index] not in _HYPHENS or index == 0 or not text[index - 1].isalpha():
        return False
    lookahead = index + 1
    while lookahead < len(text) and text[lookahead] in " \t\r":
        lookahead += 1
    if lookahead >= len(text) or text[lookahead] != "\n":
        return False
    lookahead += 1
    while lookahead < len(text) and text[lookahead] in " \t\r":
        lookahead += 1
    return lookahead < len(text) and text[lookahead].islower()


def normalize(original: str) -> NormalizedText:
    characters: list[str] = []
    origins: list[int] = []
    index = 0
    pending_space_origin: int | None = None

    while index < len(original):
        char = original[index]

        if _is_line_break_hyphenation(original, index):
            # Skip the hyphen, the line break and indentation; the word continues directly.
            index += 1
            while index < len(original) and original[index] in " \t\r\n":
                index += 1
            continue

        if char.isspace():
            if pending_space_origin is None and characters:
                pending_space_origin = index
            index += 1
            continue

        if char in _REMOVED:
            index += 1
            continue

        if pending_space_origin is not None:
            characters.append(" ")
            origins.append(pending_space_origin)
            pending_space_origin = None

        for replacement_char in _replacement(char):
            characters.append(replacement_char)
            origins.append(index)
        index += 1

    text, origins = _repair_glued_tokens("".join(characters), origins)
    return NormalizedText(text=text, segments=_compress(origins))


def _repair_glued_tokens(text: str, origins: list[int]) -> tuple[str, list[int]]:
    """Insert missing spaces in glued tokens, mapping each space to a neighbor character."""
    if not text:
        return text, origins
    inserts: set[int] = set()
    for pattern in _GLUED_PATTERNS:
        for match in pattern.finditer(text):
            inserts.add(match.end())
    if not inserts:
        return text, origins
    repaired: list[str] = []
    repaired_origins: list[int] = []
    for index, char in enumerate(text):
        if index in inserts:
            repaired.append(" ")
            repaired_origins.append(origins[index])
        repaired.append(char)
        repaired_origins.append(origins[index])
    return "".join(repaired), repaired_origins


def _compress(origins: list[int]) -> tuple[tuple[int, int, int], ...]:
    segments: list[tuple[int, int, int]] = []
    run_start = 0
    for position in range(1, len(origins) + 1):
        continues = position < len(origins) and origins[position] == origins[position - 1] + 1
        if not continues:
            segments.append((run_start, origins[run_start], position - run_start))
            run_start = position
    return tuple(segments) if origins else ()

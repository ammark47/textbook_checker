"""Parse back-of-book index lines into terms, subterms, and page locators.

An index hit is evidence that a term is part of the book's vocabulary. It is not a definition,
and a locator does not by itself identify the section that explains the term.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_LETTER = re.compile(r"^[A-Za-z]$")
_SEE = re.compile(
    r"^(?P<term>.+?)(?:,)?\s+see(?:\s+also)?\s+(?P<target>.+)$",
    re.IGNORECASE,
)
_PAGES = re.compile(
    r"^(?P<term>.+?)(?:\s*,\s*|\s+)"
    r"(?P<pages>\d{1,4}(?:\s*[\u2013\u2014-]\s*\d{1,4})?"
    r"(?:\s*,\s*\d{1,4}(?:\s*[\u2013\u2014-]\s*\d{1,4})?)*)$"
)
_PAGE_TOKEN = re.compile(r"(\d{1,4})(?:\s*[\u2013\u2014-]\s*(\d{1,4}))?")
_MAX_RANGE = 40


@dataclass(frozen=True, slots=True)
class IndexEntry:
    term: str
    pages: tuple[int, ...]
    see: str | None = None
    subterm: bool = False


def expand_pages(spec: str) -> tuple[int, ...]:
    pages: list[int] = []
    for match in _PAGE_TOKEN.finditer(spec):
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if end < start:
            start, end = end, start
        if end - start > _MAX_RANGE:
            pages.append(start)
            continue
        pages.extend(range(start, end + 1))
    return tuple(dict.fromkeys(pages))


def parse_index_line(text: str, *, indented: bool = False) -> IndexEntry | None:
    """Parse one index line. Letter dividers and empty lines return None."""
    line = " ".join(text.split())
    if not line or _LETTER.match(line):
        return None
    see = _SEE.match(line)
    if see is not None:
        term = see.group("term").strip(" ,;:")
        target = see.group("target").strip(" .")
        if term and target:
            return IndexEntry(term=term, pages=(), see=target, subterm=indented)
        return None
    pages = _PAGES.match(line)
    if pages is None:
        return None
    term = pages.group("term").strip(" ,;:")
    locators = expand_pages(pages.group("pages"))
    if not term or not locators:
        return None
    return IndexEntry(term=term, pages=locators, subterm=indented)


def is_index_continuation(text: str) -> bool:
    """A wrapped locator line continues the previous entry and has no new headword."""
    line = " ".join(text.split())
    return bool(line) and parse_index_line(line) is None and bool(_PAGE_TOKEN.search(line))

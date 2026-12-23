"""Minimal macro-economics-style excerpt for sample analysis quality gates.

Build with::

    uv run python -m engine.tests.fixtures.samples.macro_borrower_excerpt var/

Content mirrors geographic-heading false-positive scenarios (United States chapter
openers) while still surfacing a small set of author-meaningful findings
(``membrane potential`` as a deliberate cross-domain placeholder, ``current account``
used before its definition).
"""

from __future__ import annotations

import sys
from pathlib import Path

from engine.tests.fixtures.builders import PdfOptions, book, build_docx, build_pdf

_OPENING = (
    "Aggregate demand is defined as the total spending on goods and services in an economy "
    "at a given price level."
)
_EARLY_USE = (
    "When imports exceed exports, the current account deficit widens and foreign lenders "
    "demand higher yields on Treasury debt."
)
_FILLER = (
    "The United States trades with many partners. Borrowing from abroad can finance "
    "investment in the United States. Federal spending and tax policy can change total "
    "spending in the economy. Every policy choice involves a tradeoff between benefits "
    "and costs. Students often read that tradeoff on the horizontal axis when plotting "
    "total spending."
)
_CURRENT_ACCOUNT_DEF = (
    "The current account is defined as the sum of net exports, net primary income, and "
    "net secondary income between residents and the rest of the world."
)
_TECH_NO_DEF = (
    "Analysts sometimes describe debt sustainability with a membrane potential metaphor: "
    "the membrane potential shifts when capital flows reverse and risk premia spike. "
    "Review sessions revisit the membrane potential without restating the biology."
)


def macro_borrower_excerpt():
    return book(
        (
            "The United States as a Global Borrower",
            1,
            [_OPENING, _EARLY_USE, _FILLER],
        ),
        (
            "United States in the Global Economy",
            1,
            [_CURRENT_ACCOUNT_DEF, _FILLER, _FILLER, _TECH_NO_DEF],
        ),
        (
            "Fiscal Policy in the United States",
            1,
            [_FILLER, _FILLER, _TECH_NO_DEF],
        ),
        title="Macro excerpt (synthetic)",
    )


def write(directory: Path) -> None:
    source = macro_borrower_excerpt()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "macro-borrower-excerpt.docx").write_bytes(build_docx(source))
    options = PdfOptions(running_header=source.title, page_numbers=False)
    (directory / "macro-borrower-excerpt.pdf").write_bytes(build_pdf(source, options))


def main(argv: list[str] | None = None) -> None:
    args = argv if argv is not None else sys.argv[1:]
    target = Path(args[0] if args else "var")
    write(target)
    sys.stdout.write(f"Wrote macro-borrower-excerpt.pdf and .docx to {target}\n")


if __name__ == "__main__":
    main()
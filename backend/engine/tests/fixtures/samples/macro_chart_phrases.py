"""Macro graph / tradeoff excerpt aligned with evaluation fixture 23_macro_chart_phrases.

Build with::

    uv run python -m engine.tests.fixtures.samples.macro_chart_phrases var/

Ordinary chart language and closed compounds must not surface as MISSING_EXPLANATION;
``membrane potential`` is intentionally never defined.
"""

from __future__ import annotations

import sys
from pathlib import Path

from engine.tests.fixtures.builders import PdfOptions, book, build_docx, build_pdf

_SECTIONS: tuple[tuple[str, int, list[str]], ...] = (
    (
        "Chapter 1 Tradeoffs",
        1,
        [
            "Every choice involves a tradeoff between benefits and costs.",
            "Students read the tradeoff on the horizontal axis of the supply and demand graph.",
            "The tradeoff sharpens when policy shifts aggregate spending.",
        ],
    ),
    (
        "Chapter 2 Supply",
        1,
        [
            "The tradeoff appears again on the horizontal axis of each labor-market graph.",
            "Another tradeoff separates efficiency and equity in public finance.",
            "Policy shifts the horizontal axis when inflation changes the price level.",
        ],
    ),
    (
        "Chapter 3 Measurement",
        1,
        [
            "Instructors plot the tradeoff on the horizontal axis during review sessions.",
            "A second tradeoff shows up when students compare exports and imports.",
            "Aggregate spending changes still move the horizontal axis in the model.",
        ],
    ),
    (
        "Chapter 4 Signals",
        1,
        [
            "Membrane potential is never defined in this chapter. "
            "The membrane potential shifts with ion flow.",
            "The membrane potential returns toward rest between action potentials.",
            "Each neuron reports a membrane potential when instructors connect biology to macro models.",
        ],
    ),
    (
        "Chapter 5 Applications",
        1,
        [
            "A second membrane potential example appears in the review notes. "
            "The membrane potential remains the same technical placeholder across sections.",
            "Students compare exports and imports without revisiting the membrane potential definition.",
        ],
    ),
)


def macro_chart_phrases():
    return book(*_SECTIONS, title="Macro graphs and tradeoffs (synthetic)")


def write(directory: Path) -> None:
    source = macro_chart_phrases()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "macro-chart-phrases.docx").write_bytes(build_docx(source))
    options = PdfOptions(running_header=source.title, page_numbers=False)
    (directory / "macro-chart-phrases.pdf").write_bytes(build_pdf(source, options))


def main(argv: list[str] | None = None) -> None:
    args = argv if argv is not None else sys.argv[1:]
    target = Path(args[0] if args else "var")
    write(target)
    sys.stdout.write(f"Wrote macro-chart-phrases.pdf and .docx to {target}\n")


if __name__ == "__main__":
    main()
"""Generate the synthetic 90-page benchmark book used in ``docs/architecture.md``.

    uv run python -m engine.tests.fixtures.benchmark_book var/

Throughput is representative (many pages of prose), but each chapter **defines** its
rotating curriculum theme so quality-check top-N missing-explanation rows are not flooded
with benchmark template noise. Body text uses deterministic filler only—no labelled
evaluate fixtures, which intentionally contain missing concepts.
"""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

from engine.evaluation.fixtures import SyntheticBook
from engine.tests.fixtures.builders import PdfOptions, book, build_docx, build_pdf, long_paragraph

BENCHMARK_CURRICULUM_TOPICS: tuple[str, ...] = (
    "thermodynamic equilibrium",
    "vector spaces",
    "cell membranes",
    "supply curves",
    "electric fields",
    "chemical kinetics",
    "linear regression",
    "plate tectonics",
    "neural networks",
    "graph traversal",
    "optical refraction",
    "protein structure",
)


def _topic_definition(topic: str) -> str:
    name = topic[0].upper() + topic[1:] if topic else topic
    return (
        f"{name} is defined as the central technical theme of this chapter. "
        f"Readers should treat {name} as established vocabulary before the examples below."
    )


def _section_body(topic: str, *, sentences: int) -> list[str]:
    return [_topic_definition(topic), long_paragraph(topic, sentences)]


def benchmark_book(chapters: int = 30, sections_per_chapter: int = 3) -> SyntheticBook:
    topics = itertools.cycle(BENCHMARK_CURRICULUM_TOPICS)
    sections: list[tuple[str, int, list[str]]] = []
    for chapter in range(1, chapters + 1):
        topic = next(topics)
        sections.append((f"Chapter {chapter}", 1, _section_body(topic, sentences=10)))
        for sub in range(1, sections_per_chapter + 1):
            subtopic = next(topics)
            sections.append(
                (f"{chapter}.{sub} Part {sub}", 2, _section_body(subtopic, sentences=16))
            )
    return book(*sections, title="Synthetic benchmark book")


def main(directory: Path) -> None:
    source = benchmark_book()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "benchmark-book.docx").write_bytes(build_docx(source))
    options = PdfOptions(running_header=source.title, page_numbers=True)
    (directory / "benchmark-book.pdf").write_bytes(build_pdf(source, options))
    sys.stdout.write(f"Wrote benchmark-book.pdf and benchmark-book.docx to {directory}\n")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "var"))

"""Generate the synthetic 90-page benchmark book used in ``docs/architecture.md``.

    uv run python -m engine.tests.fixtures.benchmark_book var/

The prose is fixture paragraphs plus template filler, so throughput is representative of the
pipeline's cost per word, but concept and relatedness counts are not representative of real
textbooks (repeated paragraphs inflate co-occurrence).
"""

import itertools
import sys
from pathlib import Path

from engine.evaluation.fixtures import SyntheticBook, load_books
from engine.evaluation.runner import DEFAULT_FIXTURES
from engine.tests.fixtures.builders import PdfOptions, book, build_docx, build_pdf, long_paragraph

_TOPICS = (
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
    "protein folding",
)


def benchmark_book(chapters: int = 30, sections_per_chapter: int = 3) -> SyntheticBook:
    paragraphs = itertools.cycle(
        [p for b in load_books(DEFAULT_FIXTURES) for s in b.sections for p in s.paragraphs]
    )
    topics = itertools.cycle(_TOPICS)
    sections: list[tuple[str, int, list[str]]] = []
    for chapter in range(1, chapters + 1):
        sections.append(
            (f"Chapter {chapter} Topic {chapter}", 1, [long_paragraph(next(topics), 12)])
        )
        for sub in range(1, sections_per_chapter + 1):
            body = [next(paragraphs) for _ in range(8)] + [long_paragraph(next(topics), 18)]
            sections.append((f"{chapter}.{sub} Part {sub}", 2, body))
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

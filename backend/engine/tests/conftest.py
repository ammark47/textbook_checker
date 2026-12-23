"""Engine tests are plain pytest: no Django settings, database, or network are required."""

from typing import Any

import pytest

from engine.analysis.annotation import load_pipeline
from engine.evaluation.fixtures import SyntheticBook
from engine.tests.fixtures.builders import book, long_paragraph


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "nlp" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.slow)


@pytest.fixture(scope="session")
def nlp() -> Any:
    """The installed spaCy pipeline, loaded once (it is a local package, not a download)."""
    return load_pipeline()


@pytest.fixture
def structured_book() -> SyntheticBook:
    return book(
        ("Chapter 1 Vectors", 1, [long_paragraph("vectors"), long_paragraph("scalars")]),
        ("1.1 Vector addition", 2, [long_paragraph("vector addition")]),
        ("1.2 Scalar multiplication", 2, [long_paragraph("scalar multiplication")]),
        ("Chapter 2 Matrices", 1, [long_paragraph("matrices")]),
        ("2.1 Matrix products", 2, [long_paragraph("matrix products")]),
        (
            "Exercises",
            2,
            ["Exercise 2.1 Compute the product of two matrices.", "Exercise 2.2 Prove it."],
        ),
        (
            "Glossary",
            1,
            ["Vector: a quantity with magnitude and direction.", "Matrix: a rectangular array."],
        ),
    )

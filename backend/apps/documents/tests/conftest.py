from collections.abc import Callable

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from engine.tests.fixtures.builders import book, build_pdf, long_paragraph

type UploadFactory = Callable[..., SimpleUploadedFile]


@pytest.fixture(scope="session")
def textbook_pdf() -> bytes:
    return build_pdf(
        book(
            ("Chapter 1 Vectors", 1, [long_paragraph("vectors"), long_paragraph("scalars")]),
            ("1.1 Vector addition", 2, [long_paragraph("vector addition")]),
            ("Chapter 2 Matrices", 1, [long_paragraph("matrices")]),
            ("Glossary", 1, ["Vector: a quantity with magnitude and direction."]),
        )
    )


@pytest.fixture
def make_upload(textbook_pdf: bytes) -> UploadFactory:
    def make(content: bytes | None = None, name: str = "textbook.pdf") -> SimpleUploadedFile:
        return SimpleUploadedFile(name, textbook_pdf if content is None else content)

    return make

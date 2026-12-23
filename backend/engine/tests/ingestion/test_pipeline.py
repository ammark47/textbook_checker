"""Round-trip tests through real PDF and DOCX files generated at test time."""

import io

import pytest
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen.canvas import Canvas

from engine.evaluation.fixtures import SyntheticBook
from engine.ingestion.configuration import IngestionConfiguration
from engine.ingestion.errors import (
    EmptyDocumentError,
    EncryptedDocumentError,
    MalformedDocumentError,
    OcrRequiredError,
    PageLimitExceededError,
)
from engine.ingestion.pipeline import ingest
from engine.ingestion.schemas import BlockKind, DocumentFormat, SectionKind
from engine.tests.fixtures.builders import (
    MALFORMED_PDF,
    PdfOptions,
    book,
    build_blank_pdf,
    build_docx,
    build_empty_docx,
    build_encrypted_pdf,
    build_flat_pdf,
    build_image_only_pdf,
    build_owner_only_encrypted_pdf,
    build_pdf,
    long_paragraph,
)


def _chapter_headings(document: object) -> list[str]:
    return [s.heading for s in document.sections if s.depth == 0]  # type: ignore[attr-defined]


def test_docx_round_trip_preserves_structure(structured_book: SyntheticBook) -> None:
    document = ingest(io.BytesIO(build_docx(structured_book)))

    assert document.format == DocumentFormat.DOCX
    assert _chapter_headings(document) == ["Chapter 1 Vectors", "Chapter 2 Matrices", "Glossary"]
    assert document.page_count == 3
    assert document.word_count > 100
    glossary = [b for b in document.blocks if b.kind == BlockKind.GLOSSARY_ENTRY]
    assert [b.normalized_text.split(":")[0] for b in glossary] == ["Vector", "Matrix"]


def test_pdf_round_trip_uses_typography_for_structure(structured_book: SyntheticBook) -> None:
    document = ingest(io.BytesIO(build_pdf(structured_book)))

    assert document.format == DocumentFormat.PDF
    assert _chapter_headings(document) == ["Chapter 1 Vectors", "Chapter 2 Matrices", "Glossary"]
    subsections = [s.heading for s in document.sections if s.depth == 1]
    assert "1.1 Vector addition" in subsections
    assert document.sections[0].start_page == 1
    first_paragraph = next(b for b in document.blocks if b.kind == BlockKind.PARAGRAPH)
    assert first_paragraph.locator["page"] == 1
    assert len(first_paragraph.locator["bbox"]) == 4


def test_pdf_outline_drives_heading_levels(structured_book: SyntheticBook) -> None:
    document = ingest(io.BytesIO(build_pdf(structured_book, PdfOptions(outline=True))))

    assert document.statistics["outline_entries"] == len(structured_book.sections)
    assert _chapter_headings(document) == ["Chapter 1 Vectors", "Chapter 2 Matrices", "Glossary"]


def test_pdf_glossary_splits_bold_headwords() -> None:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=letter)
    canvas.setFont("Helvetica-Bold", 20)
    canvas.drawString(72, 740, "Chapter 1 Markets")
    canvas.setFont("Helvetica", 10)
    canvas.drawString(72, 710, long_paragraph("markets"))
    canvas.setFont("Helvetica-Bold", 14)
    canvas.drawString(72, 640, "Key Terms")
    y = 610
    entries = [
        ("supply", "the relationship between price and the quantity supplied"),
        ("demand", "the relationship between price and the quantity demanded"),
    ]
    for term, definition in entries:
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawString(72, y, term)
        canvas.setFont("Helvetica", 10)
        canvas.drawString(72 + canvas.stringWidth(f"{term} ", "Helvetica-Bold", 10), y, definition)
        y -= 16
    canvas.save()

    document = ingest(io.BytesIO(buffer.getvalue()))
    glossary = [
        block.normalized_text for block in document.blocks if block.kind == BlockKind.GLOSSARY_ENTRY
    ]

    assert any(text.startswith("supply ") for text in glossary)
    assert any(text.startswith("demand ") for text in glossary)
    assert not any("supply" in text and "demand" in text for text in glossary)


def test_pdf_extraction_splits_tightly_spaced_words() -> None:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=letter)
    canvas.setFont("Helvetica", 12)
    canvas.drawString(72, 720, "2.3")
    # Place the next word close enough that pdfplumber's default gap of 3 would glue it.
    canvas.drawString(88, 720, "Confronting")
    canvas.drawString(72, 700, "(AD)and aggregate supply returns later in the chapter.")
    canvas.drawString(72, 680, long_paragraph("demand"))
    canvas.save()

    document = ingest(io.BytesIO(buffer.getvalue()))

    text = " ".join(block.normalized_text for block in document.blocks)
    assert "2.3 Confronting" in text or "2.3Confronting" not in text
    assert "(AD)and" not in text
    assert "AD" in text


def test_pdf_running_headers_and_page_numbers_are_artifacts(structured_book: SyntheticBook) -> None:
    options = PdfOptions(running_header="Linear Algebra for Everyone", page_numbers=True)

    document = ingest(io.BytesIO(build_pdf(structured_book, options)))

    artifacts = [b for b in document.blocks if b.kind == BlockKind.PAGE_ARTIFACT]
    assert {b.normalized_text for b in artifacts} >= {"Linear Algebra for Everyone", "1", "2"}
    assert not any(
        "Linear Algebra for Everyone" in b.normalized_text
        for b in document.blocks
        if b.is_substantive
    )


def test_pdf_two_column_layout_reads_left_column_first() -> None:
    left = " ".join(f"Alpha sentence number {i} about rivers." for i in range(60))
    source = book(("Chapter 1 Rivers", 1, [left, "Omega closing paragraph about deltas."]))

    document = ingest(io.BytesIO(build_pdf(source, PdfOptions(two_columns=True))))

    text = " ".join(b.normalized_text for b in document.blocks if b.is_substantive)
    assert text.index("number 0 ") < text.index("number 59 ") < text.index("Omega")
    assert document.statistics["multi_column_pages"] >= 1


def test_owner_password_only_pdf_is_readable(structured_book: SyntheticBook) -> None:
    pdf = build_owner_only_encrypted_pdf(build_pdf(structured_book))

    document = ingest(io.BytesIO(pdf))

    assert document.word_count > 100


def test_password_protected_pdf_is_rejected(structured_book: SyntheticBook) -> None:
    with pytest.raises(EncryptedDocumentError):
        ingest(io.BytesIO(build_encrypted_pdf(build_pdf(structured_book))))


def test_malformed_pdf_is_rejected() -> None:
    with pytest.raises(MalformedDocumentError):
        ingest(io.BytesIO(MALFORMED_PDF))


def test_image_only_pdf_requires_ocr() -> None:
    with pytest.raises(OcrRequiredError):
        ingest(io.BytesIO(build_image_only_pdf()))


def test_blank_pdf_is_empty() -> None:
    with pytest.raises(EmptyDocumentError):
        ingest(io.BytesIO(build_blank_pdf()))


def test_empty_docx_is_empty() -> None:
    with pytest.raises(EmptyDocumentError):
        ingest(io.BytesIO(build_empty_docx()))


def test_page_limit_is_enforced(structured_book: SyntheticBook) -> None:
    with pytest.raises(PageLimitExceededError):
        ingest(io.BytesIO(build_pdf(structured_book)), IngestionConfiguration(max_pages=1))


def test_progress_callback_receives_stages(structured_book: SyntheticBook) -> None:
    stages: list[str] = []

    ingest(io.BytesIO(build_pdf(structured_book)), progress=lambda stage, _p: stages.append(stage))

    assert stages[0] == "extracting"
    assert stages[-1] == "structuring"


def test_offsets_map_back_to_original_text(structured_book: SyntheticBook) -> None:
    document = ingest(io.BytesIO(build_pdf(structured_book)))

    for block in document.blocks:
        for normalized_start, original_start, length in block.offset_map:
            normalized = block.normalized_text[normalized_start : normalized_start + length]
            original = block.original_text[original_start : original_start + length]
            assert normalized.replace(" ", "") == original.replace("\n", "").replace(" ", "")


def test_pdf_and_docx_keep_bold_and_italic_runs() -> None:
    source = book(
        (
            "Chapter 1 Cells",
            1,
            [
                "The term **membrane potential** is printed in bold and *osmosis* is italic.",
                long_paragraph("cells"),
            ],
        )
    )
    for payload in (build_pdf(source), build_docx(source)):
        document = ingest(io.BytesIO(payload))
        paragraph = next(
            block for block in document.blocks if "membrane potential" in block.normalized_text
        )
        emphasis = paragraph.style.get("emphasis")
        assert isinstance(emphasis, list | tuple)
        texts = [
            paragraph.normalized_text[int(span["start"]) : int(span["end"])] for span in emphasis
        ]
        joined = " ".join(texts)
        assert "membrane" in joined
        assert "potential" in joined
        assert "osmosis" in joined


def test_document_without_headings_gets_synthetic_sections() -> None:
    pdf = build_flat_pdf([long_paragraph(f"history {i}", 30) for i in range(12)])

    document = ingest(io.BytesIO(pdf))

    assert all(section.kind == SectionKind.SYNTHETIC for section in document.sections)
    assert any(w.code == "NO_STRUCTURE_DETECTED" for w in document.warnings)

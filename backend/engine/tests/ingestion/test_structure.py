from engine.evaluation.fixtures import SyntheticBook, to_ingested_document
from engine.ingestion.configuration import IngestionConfiguration
from engine.ingestion.schemas import (
    BlockKind,
    DocumentFormat,
    ParsedDocument,
    RawBlock,
    SectionKind,
)
from engine.ingestion.structure import build_document
from engine.tests.fixtures.builders import book, long_paragraph


def _headings(document_sections: tuple[object, ...]) -> list[tuple[str, int, str]]:
    return [(s.heading, s.depth, s.kind.value) for s in document_sections]  # type: ignore[attr-defined]


def test_builds_hierarchy_from_declared_levels(structured_book: SyntheticBook) -> None:
    document = to_ingested_document(structured_book)

    assert _headings(document.sections) == [
        ("Chapter 1 Vectors", 0, "CHAPTER"),
        ("1.1 Vector addition", 1, "SECTION"),
        ("1.2 Scalar multiplication", 1, "SECTION"),
        ("Chapter 2 Matrices", 0, "CHAPTER"),
        ("2.1 Matrix products", 1, "SECTION"),
        ("Exercises", 1, "SECTION"),
        ("Glossary", 0, "GLOSSARY"),
    ]
    assert [s.number for s in document.sections[:3]] == ["1", "1.1", "1.2"]
    assert document.sections[1].parent_index == 0
    assert document.sections[4].parent_index == 3


def test_classifies_exercises_and_glossary_entries(structured_book: SyntheticBook) -> None:
    document = to_ingested_document(structured_book)
    kinds_by_section = {
        document.sections[block.section_index].heading: block.kind
        for block in document.blocks
        if block.kind != BlockKind.HEADING
    }

    assert kinds_by_section["Exercises"] == BlockKind.EXERCISE
    assert kinds_by_section["Glossary"] == BlockKind.GLOSSARY_ENTRY
    assert kinds_by_section["Chapter 1 Vectors"] == BlockKind.PARAGRAPH


def test_table_of_contents_is_not_substantive() -> None:
    document = to_ingested_document(
        book(
            ("Contents", 1, ["1 Vectors 3", "2 Matrices 9", "Glossary 15"]),
            ("Chapter 1 Vectors", 1, [long_paragraph("vectors")]),
        )
    )
    toc = [block for block in document.blocks if block.kind == BlockKind.TOC_ENTRY]

    assert len(toc) == 3
    assert not any(block.is_substantive for block in toc)
    assert document.sections[0].kind == SectionKind.FRONT_MATTER


def test_numbered_body_prose_ends_the_table_of_contents() -> None:
    document = to_ingested_document(
        book(
            ("Contents", 1, ["1 Vectors 3", "2 Matrices 9"]),
            (
                "Chapter 1 Vectors",
                1,
                [
                    "In 2012 and 2013 the economy grew, and the same pattern "
                    "appeared again in 2014. Readers then compare those years "
                    "with the later recovery."
                ],
            ),
        )
    )

    body = [block for block in document.blocks if "2012" in block.normalized_text]
    assert body
    assert all(block.kind != BlockKind.TOC_ENTRY for block in body)


def test_dotted_leader_toc_is_detected_without_heading() -> None:
    parsed = ParsedDocument(
        format=DocumentFormat.PDF,
        page_count=1,
        blocks=[
            RawBlock(text="Vectors .......... 3\nMatrices .......... 9\nIndex .......... 20"),
            RawBlock(text="Chapter 1 Vectors", font_size=20, bold=True),
            RawBlock(text=long_paragraph("vectors"), font_size=10),
        ],
    )

    document = build_document(parsed, IngestionConfiguration(), "test")

    assert document.blocks[0].kind == BlockKind.TOC_ENTRY


def test_font_size_ranks_headings_when_no_structure_is_declared() -> None:
    parsed = ParsedDocument(
        format=DocumentFormat.PDF,
        page_count=2,
        blocks=[
            RawBlock(text="Mechanics", font_size=20, page_number=1),
            RawBlock(text=long_paragraph("motion"), font_size=10, page_number=1, line_count=4),
            RawBlock(text="Forces and motion", font_size=14, page_number=1),
            RawBlock(text=long_paragraph("forces"), font_size=10, page_number=2, line_count=4),
        ],
    )

    document = build_document(parsed, IngestionConfiguration(), "test")

    assert [(s.heading, s.depth) for s in document.sections] == [
        ("Mechanics", 0),
        ("Forces and motion", 1),
    ]


def test_repeated_page_headers_and_numbers_become_artifacts() -> None:
    blocks: list[RawBlock] = []
    for page in range(1, 6):
        blocks.append(
            RawBlock(
                text="Introductory Physics",
                font_size=8,
                page_number=page,
                relative_top=0.03,
                relative_bottom=0.05,
            )
        )
        blocks.append(
            RawBlock(
                text=long_paragraph("energy"),
                font_size=10,
                page_number=page,
                relative_top=0.2,
                relative_bottom=0.6,
                line_count=5,
            )
        )
        blocks.append(
            RawBlock(
                text=str(page),
                font_size=8,
                page_number=page,
                relative_top=0.95,
                relative_bottom=0.97,
            )
        )
    parsed = ParsedDocument(format=DocumentFormat.PDF, page_count=5, blocks=blocks)

    document = build_document(parsed, IngestionConfiguration(), "test")

    artifacts = [block for block in document.blocks if block.kind == BlockKind.PAGE_ARTIFACT]
    assert len(artifacts) == 10
    assert all(
        block.kind == BlockKind.PARAGRAPH
        for block in document.blocks
        if "energy" in block.normalized_text
    )


def test_falls_back_to_synthetic_sections_without_headings() -> None:
    parsed = ParsedDocument(
        format=DocumentFormat.PDF,
        page_count=3,
        blocks=[RawBlock(text=long_paragraph(f"topic {i}", 20), font_size=10) for i in range(6)],
    )

    document = build_document(parsed, IngestionConfiguration(synthetic_section_words=300), "test")

    assert len(document.sections) > 1
    assert all(section.kind == SectionKind.SYNTHETIC for section in document.sections)
    assert any(warning.code == "NO_STRUCTURE_DETECTED" for warning in document.warnings)


def test_content_before_first_heading_becomes_front_matter() -> None:
    parsed = ParsedDocument(
        format=DocumentFormat.DOCX,
        page_count=None,
        blocks=[
            RawBlock(text="To my students."),
            RawBlock(text="Chapter 1 Basics", declared_heading_level=1),
            RawBlock(text=long_paragraph("basics")),
        ],
    )

    document = build_document(parsed, IngestionConfiguration(), "test")

    assert document.sections[0].kind == SectionKind.FRONT_MATTER
    assert document.sections[1].heading == "Chapter 1 Basics"


def test_captions_and_examples_are_classified() -> None:
    document = to_ingested_document(
        book(
            (
                "Chapter 1 Optics",
                1,
                [
                    "Figure 1.2 A ray diagram for a convex lens.",
                    "Example 1.1: A lens with focal length 10 cm forms an image.",
                    long_paragraph("optics"),
                ],
            )
        )
    )
    kinds = [block.kind for block in document.blocks]

    assert BlockKind.CAPTION in kinds
    assert BlockKind.EXAMPLE in kinds


def test_detects_english() -> None:
    document = to_ingested_document(
        book(
            (
                "Chapter 1",
                1,
                [
                    "This textbook chapter is written in English for students and teachers.",
                    long_paragraph("waves", 12),
                ],
            )
        )
    )

    assert document.language == "en"


def test_undotted_toc_callouts_and_answer_key_do_not_become_teaching_sections() -> None:
    parsed = ParsedDocument(
        format=DocumentFormat.PDF,
        page_count=8,
        blocks=[
            RawBlock(text="Contents", font_size=18, bold=True, page_number=1),
            RawBlock(text="Chapter 1 Choice 3", font_size=10, page_number=1),
            RawBlock(text="1.1 Scarcity 4", font_size=10, page_number=1),
            RawBlock(text="Key Terms 12", font_size=10, page_number=1),
            RawBlock(text="Preface", font_size=9, page_number=1),
            RawBlock(text="Preface", font_size=16, bold=True, page_number=2),
            RawBlock(text=long_paragraph("preface"), font_size=10, page_number=2, line_count=4),
            RawBlock(text="Chapter 1 Choice", font_size=20, bold=True, page_number=3),
            RawBlock(text="1.1 Scarcity", font_size=14, bold=True, page_number=3),
            RawBlock(text=long_paragraph("scarcity"), font_size=10, page_number=3, line_count=4),
            RawBlock(text="BRING IT HOME", font_size=12, bold=True, page_number=4),
            RawBlock(text=long_paragraph("housing"), font_size=10, page_number=4, line_count=4),
            RawBlock(text="21 21 • Key Terms 12", font_size=14, bold=True, page_number=5),
            RawBlock(
                text="Scarcity: unlimited wants and limited resources.", font_size=10, page_number=5
            ),
            RawBlock(text="Answer Key", font_size=16, bold=True, page_number=6),
            RawBlock(text="Chapter 1", font_size=14, bold=True, page_number=6),
            RawBlock(
                text="1. Scarcity means human wants exceed resources.", font_size=10, page_number=6
            ),
            RawBlock(text="Index", font_size=16, bold=True, page_number=7),
            RawBlock(text="A", font_size=14, bold=True, page_number=7),
            RawBlock(text="aggregate demand 201", font_size=10, page_number=7),
        ],
    )

    document = build_document(parsed, IngestionConfiguration(), "test")
    headings = [section.heading for section in document.sections]
    kinds = {section.heading: section.kind for section in document.sections}

    assert "Chapter 1 Choice 3" not in headings
    assert "BRING IT HOME" not in headings
    assert "A" not in headings
    assert kinds["Key Terms"] == SectionKind.GLOSSARY
    assert kinds["Answer Key"] == SectionKind.BACK_MATTER
    assert all(
        section.kind == SectionKind.BACK_MATTER
        for section in document.sections
        if section.heading in {"Chapter 1", "Index"}
    )
    glossary = [block for block in document.blocks if block.kind == BlockKind.GLOSSARY_ENTRY]
    assert glossary
    assert glossary[0].normalized_text.startswith("Scarcity:")
    assert any(block.kind == BlockKind.TOC_ENTRY for block in document.blocks)


def test_bold_glossary_lines_split_and_wrapped_definitions_stay_together() -> None:
    parsed = ParsedDocument(
        format=DocumentFormat.PDF,
        page_count=3,
        blocks=[
            RawBlock(text="Chapter 1 Markets", font_size=20, bold=True, page_number=1),
            RawBlock(text=long_paragraph("markets"), font_size=10, page_number=1, line_count=4),
            RawBlock(text="Key Terms", font_size=14, bold=True, page_number=2),
            RawBlock(
                text=(
                    "supply the relationship between price and quantity\n"
                    "supplied of a certain good\n"
                    "demand the relationship between price and quantity demanded"
                ),
                font_size=10,
                page_number=2,
                line_count=3,
                starts_bold=True,
                locator={"starts_bold_lines": [True, False, True]},
            ),
            RawBlock(
                text="of a certain good or service",
                font_size=10,
                page_number=3,
                starts_bold=False,
                locator={"starts_bold_lines": [False]},
            ),
        ],
    )

    document = build_document(parsed, IngestionConfiguration(), "test")
    glossary = [
        block.normalized_text for block in document.blocks if block.kind == BlockKind.GLOSSARY_ENTRY
    ]

    assert glossary == [
        "supply the relationship between price and quantity supplied of a certain good",
        "demand the relationship between price and quantity demanded of a certain good or service",
    ]


def test_titled_sections_before_the_first_chapter_are_front_matter() -> None:
    parsed = ParsedDocument(
        format=DocumentFormat.PDF,
        page_count=2,
        blocks=[
            RawBlock(text="Senior contributing authors", font_size=16, bold=True, page_number=1),
            RawBlock(text=long_paragraph("authors"), font_size=10, page_number=1, line_count=4),
            RawBlock(
                text="1 Choice in a World of Scarcity", font_size=20, bold=True, page_number=2
            ),
            RawBlock(text=long_paragraph("choice"), font_size=10, page_number=2, line_count=4),
        ],
    )

    document = build_document(parsed, IngestionConfiguration(), "test")
    kinds = {section.heading: section.kind for section in document.sections}

    assert kinds["Senior contributing authors"] == SectionKind.FRONT_MATTER
    assert kinds["1 Choice in a World of Scarcity"] == SectionKind.CHAPTER


def test_chapter_running_headers_are_artifacts() -> None:
    blocks: list[RawBlock] = []
    for page in range(1, 5):
        blocks.append(
            RawBlock(
                text=f"{40 + page} 2 • Elasticity",
                font_size=8,
                page_number=page,
                relative_top=0.04,
                relative_bottom=0.06,
            )
        )
        blocks.append(
            RawBlock(
                text="Chapter 2 Elasticity" if page == 1 else long_paragraph("elasticity"),
                font_size=20 if page == 1 else 10,
                bold=page == 1,
                page_number=page,
                relative_top=0.2,
                relative_bottom=0.5,
                line_count=1 if page == 1 else 5,
            )
        )
    parsed = ParsedDocument(format=DocumentFormat.PDF, page_count=4, blocks=blocks)

    document = build_document(parsed, IngestionConfiguration(), "test")

    artifacts = [
        block.normalized_text for block in document.blocks if block.kind == BlockKind.PAGE_ARTIFACT
    ]
    assert any("Elasticity" in text and text[0].isdigit() for text in artifacts)
    assert [section.heading for section in document.sections] == ["Chapter 2 Elasticity"]


def test_index_entries_are_parsed_into_terms_and_pages() -> None:
    parsed = ParsedDocument(
        format=DocumentFormat.PDF,
        page_count=3,
        blocks=[
            RawBlock(text="Chapter 1 Markets", font_size=20, bold=True, page_number=1),
            RawBlock(text=long_paragraph("markets"), font_size=10, page_number=1, line_count=4),
            RawBlock(text="Index", font_size=16, bold=True, page_number=3),
            RawBlock(
                text="demand curve, 1-2\nelasticity see demand curve",
                font_size=10,
                page_number=3,
                line_count=2,
                locator={"line_x0s": [72.0, 72.0]},
            ),
        ],
    )

    document = build_document(parsed, IngestionConfiguration(), "test")
    entries = [block for block in document.blocks if block.kind == BlockKind.INDEX_ENTRY]

    assert entries[0].locator["index_term"] == "demand curve"
    assert entries[0].locator["index_pages"] == [1, 2]
    assert entries[1].locator["index_see"] == "demand curve"

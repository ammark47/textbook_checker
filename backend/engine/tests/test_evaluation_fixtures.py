import io
from typing import Any

import pytest

from engine.analysis.configuration import AnalysisConfiguration
from engine.analysis.pipeline import analyze
from engine.evaluation.fixtures import load_book, load_books, to_ingested_document
from engine.evaluation.metrics import ALL_RULES
from engine.evaluation.runner import DEFAULT_FIXTURES, evaluate
from engine.ingestion.pipeline import ingest
from engine.ingestion.schemas import IngestedDocument
from engine.tests.fixtures.builders import PdfOptions, build_docx, build_pdf


def test_fixtures_are_well_formed() -> None:
    books = load_books(DEFAULT_FIXTURES)

    assert len(books) == 25
    for book in books:
        assert book.sections, book.name
        assert set(book.labelled_rules) <= set(ALL_RULES), book.name
        for expected in book.expected_findings:
            assert expected.rule in (book.labelled_rules or ALL_RULES), book.name


@pytest.mark.parametrize("name", ["01_eigenvalue_used_early", "07_broken_section_reference"])
def test_fixture_findings_survive_real_docx_and_pdf_files(name: str, nlp: Any) -> None:
    book = load_book(DEFAULT_FIXTURES / f"{name}.toml")

    def signature(document: IngestedDocument) -> set[tuple[str, str | None, str]]:
        result = analyze(document, AnalysisConfiguration.from_dict(book.configuration), nlp=nlp)
        return {
            (
                f.rule,
                result.concepts[f.concept].normalized_name if f.concept is not None else None,
                document.sections[f.section_index].number if f.section_index is not None else "",
            )
            for f in result.findings
        }

    direct = signature(to_ingested_document(book))
    assert direct
    assert signature(ingest(io.BytesIO(build_docx(book)))) == direct
    pdf = build_pdf(book, PdfOptions(running_header=book.title, page_numbers=True))
    assert signature(ingest(io.BytesIO(pdf))) == direct


def test_clean_exercise_fixture_has_no_missing_explanation_false_positives(nlp: Any) -> None:
    book = load_book(DEFAULT_FIXTURES / "16_clean_with_exercises.toml")
    document = to_ingested_document(book)
    result = analyze(document, AnalysisConfiguration.from_dict(book.configuration), nlp=nlp)
    assert not any(finding.rule == "MISSING_EXPLANATION" for finding in result.findings)


def test_evaluation_reports_counts_from_a_real_run(nlp: Any) -> None:
    report = evaluate(nlp=nlp)

    assert report["fixtures"] == 25
    me = report["per_rule"]["MISSING_EXPLANATION"]
    assert me["false_positives"] == 0
    assert set(report["per_rule"]) == set(ALL_RULES)
    expected = sum(len(book.expected_findings) for book in load_books(DEFAULT_FIXTURES))
    micro = report["micro"]
    assert micro["true_positives"] + micro["false_negatives"] == expected

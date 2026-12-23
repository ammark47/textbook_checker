import json
from pathlib import Path

import pytest

from engine.cli import EXIT_OK, EXIT_UNPROCESSABLE, EXIT_USAGE, main
from engine.evaluation.fixtures import SyntheticBook
from engine.tests.fixtures.builders import MALFORMED_PDF, build_docx

FIXTURE = """
title = "Tiny"
labelled_rules = ["BROKEN_SECTION_REFERENCE"]

[[sections]]
heading = "Chapter 1 Vectors"
paragraphs = ["A vector has a direction. See Section 9.9 for the vector proofs."]

[[expected_findings]]
rule = "BROKEN_SECTION_REFERENCE"
section = "1"
"""


@pytest.fixture
def docx_file(tmp_path: Path, structured_book: SyntheticBook) -> Path:
    path = tmp_path / "book.docx"
    path.write_bytes(build_docx(structured_book))
    return path


def test_ingest_prints_structure(docx_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["ingest", str(docx_file)]) == EXIT_OK

    output = capsys.readouterr().out
    assert "[CHAPTER] Chapter 1 Vectors" in output
    assert "[GLOSSARY] Glossary" in output


@pytest.mark.slow
def test_analyze_writes_json_report(docx_file: Path, tmp_path: Path) -> None:
    output = tmp_path / "out" / "report.json"

    assert main(["analyze", str(docx_file), "--scoring", "baseline", "--output", str(output)]) == 0

    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["configuration"]["scoring_method"] == "baseline"
    assert {"concepts", "sections", "findings", "prerequisites"} <= report.keys()


@pytest.mark.slow
def test_walkthrough_writes_html_from_document(docx_file: Path, tmp_path: Path) -> None:
    output = tmp_path / "book.walkthrough.html"

    assert main(["walkthrough", str(docx_file), "--output", str(output)]) == EXIT_OK

    html = output.read_text(encoding="utf-8")
    assert "Diagnosis walkthrough" in html
    assert "Walk through the findings" in html


@pytest.mark.slow
def test_analyze_summary(docx_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["analyze", str(docx_file), "--top", "3"]) == EXIT_OK

    assert "Highest-burden sections:" in capsys.readouterr().out


def test_usage_errors(docx_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad_config = tmp_path / "config.json"
    bad_config.write_text('{"relatedness_window_words": -1}', encoding="utf-8")

    assert main(["analyze", str(tmp_path / "missing.pdf")]) == EXIT_USAGE
    assert main(["analyze", str(docx_file), "--config", str(bad_config)]) == EXIT_USAGE
    assert "relatedness_window_words" in capsys.readouterr().err


def test_unprocessable_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "broken.pdf"
    path.write_bytes(MALFORMED_PDF)

    assert main(["ingest", str(path)]) == EXIT_UNPROCESSABLE
    assert "error:" in capsys.readouterr().err


@pytest.mark.slow
def test_evaluate_reports_measured_metrics(tmp_path: Path) -> None:
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (fixtures / "tiny.toml").write_text(FIXTURE, encoding="utf-8")
    output = tmp_path / "report.json"

    assert main(["evaluate", "--fixtures", str(fixtures), "--output", str(output)]) == EXIT_OK
    assert main(["evaluate", "--fixtures", str(fixtures), "--compare", str(output)]) == EXIT_OK

    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["fixtures"] == 1
    assert report["per_rule"]["BROKEN_SECTION_REFERENCE"]["true_positives"] == 1
    assert report["per_rule"]["BROKEN_SECTION_REFERENCE"]["false_positives"] == 0


def test_evaluate_without_fixtures_is_a_usage_error(tmp_path: Path) -> None:
    assert main(["evaluate", "--fixtures", str(tmp_path)]) == EXIT_USAGE

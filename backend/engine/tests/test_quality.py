import json
from pathlib import Path

import pytest

from engine.analysis.configuration import AnalysisConfiguration
from engine.analysis.pipeline import analyze
from engine.analysis.report import result_to_dict
from engine.cli import EXIT_OK, main
from engine.ingestion.pipeline import ingest
from engine.quality.diagnose import diagnose_report
from engine.quality.gates import QualityGates, check_gates
from engine.tests.fixtures.benchmark_book import main as build_benchmark
from engine.tests.fixtures.samples.macro_borrower_excerpt import write as write_macro_excerpt
from engine.tests.fixtures.samples.macro_chart_phrases import write as write_macro_chart
from engine.tests.fixtures.samples.macro_openstax_walkthrough import (
    write as write_macro_walkthrough,
)


def _minimal_report(*findings: dict) -> dict:
    return {
        "engine_version": "test",
        "configuration": {
            "diagnostic_unigram_zipf": 3.5,
            "missing_unigram_zipf": 4.0,
        },
        "document": {"title": "Sample"},
        "findings": list(findings),
    }


def test_diagnose_flags_familiar_general_english_phrases() -> None:
    report = _minimal_report(
        {
            "rule": "MISSING_EXPLANATION",
            "severity": "HIGH",
            "evidence_score": 0.9,
            "title": "\u201chorizontal axis\u201d is never explained",
            "concept": "horizontal axis",
            "section": {"heading": "Graphs"},
        },
    )
    diagnosis = diagnose_report(report, label="unit")
    kinds = {pattern["kind"] for item in diagnosis["flags"] for pattern in item["patterns"]}
    assert "familiar_general_english" in kinds
    assert diagnosis["missing_explanation_top"]["suspect_pattern_hits"] == 1


def test_diagnose_flags_proper_name_and_denylist() -> None:
    report = _minimal_report(
        {
            "rule": "MISSING_EXPLANATION",
            "severity": "HIGH",
            "evidence_score": 0.9,
            "title": "\u201cUnited States\u201d is never explained",
            "concept": "united state",
            "section": {"heading": "The United States as a Global Borrower"},
        },
        {
            "rule": "USE_BEFORE_EXPLANATION",
            "severity": "MEDIUM",
            "evidence_score": 0.6,
            "title": "\u201ceigenvalue\u201d is used before explanation",
            "concept": "eigenvalue",
            "section": {"heading": "Spectra"},
        },
    )
    diagnosis = diagnose_report(report, label="unit")
    kinds = {pattern["kind"] for item in diagnosis["flags"] for pattern in item["patterns"]}
    assert "denylist_pattern" in kinds
    assert "proper_name_phrase" in kinds
    assert diagnosis["missing_explanation_top"]["denylist_hits"] == 1


def test_gates_fail_on_low_recall() -> None:
    evaluation = {
        "micro": {"recall": 0.95},
        "per_rule": {"MISSING_EXPLANATION": {"recall": 0.9}},
    }
    report = check_gates(evaluation=evaluation, diagnoses=[], gates=QualityGates())
    assert not report.passed


def test_gates_fail_on_missing_explanation_false_positives() -> None:
    evaluation = {
        "micro": {"recall": 1.0},
        "per_rule": {"MISSING_EXPLANATION": {"recall": 1.0, "false_positives": 1}},
    }
    report = check_gates(evaluation=evaluation, diagnoses=[], gates=QualityGates())
    assert not report.passed


def test_gates_pass_with_fixture_recall_and_clean_samples() -> None:
    evaluation = {
        "micro": {"recall": 1.0},
        "per_rule": {"MISSING_EXPLANATION": {"recall": 1.0}},
    }
    diagnosis = diagnose_report(
        _minimal_report(
            {
                "rule": "MISSING_EXPLANATION",
                "severity": "MEDIUM",
                "evidence_score": 0.55,
                "title": "\u201ccommensalism\u201d is never explained",
                "concept": "commensalism",
                "section": {"heading": "Symbiosis"},
            }
        ),
        label="clean",
    )
    report = check_gates(evaluation=evaluation, diagnoses=[diagnosis], gates=QualityGates())
    assert report.passed


@pytest.mark.slow
def test_benchmark_sample_top_missing_is_author_ready(tmp_path: Path) -> None:
    var_dir = tmp_path / "var"
    build_benchmark(var_dir)
    with (var_dir / "benchmark-book.pdf").open("rb") as stream:
        document = ingest(stream)
    report = result_to_dict(analyze(document, AnalysisConfiguration()), document)
    missing = sorted(
        (f for f in report["findings"] if f.get("rule") == "MISSING_EXPLANATION"),
        key=lambda row: float(row.get("evidence_score") or 0.0),
        reverse=True,
    )[:20]
    assert not missing, missing[:3]
    diagnosis = diagnose_report(report, label="benchmark")
    top = diagnosis["missing_explanation_top"]
    assert top["curriculum_topic_hits"] == 0
    assert top["high_severity_missing_rows"] == 0


@pytest.mark.slow
def test_macro_borrower_sample_has_no_united_states_missing_explanation(tmp_path: Path) -> None:
    var_dir = tmp_path / "var"
    write_macro_excerpt(var_dir)

    with (var_dir / "macro-borrower-excerpt.pdf").open("rb") as stream:
        document = ingest(stream)
    report = result_to_dict(analyze(document, AnalysisConfiguration()), document)
    missing = [f for f in report["findings"] if f.get("rule") == "MISSING_EXPLANATION"]
    assert not any("United States" in (f.get("title") or "") for f in missing)
    missing_titles = [f.get("title") or "" for f in missing]
    banned = ("tradeoff", "horizontal axis")
    assert not any(
        phrase in title.lower() for title in missing_titles for phrase in banned
    ), missing_titles
    missing_concepts = {f.get("concept") for f in missing}
    assert "membrane potential" in missing_concepts, missing
    use_before = [f for f in report["findings"] if f.get("rule") == "USE_BEFORE_EXPLANATION"]
    use_concepts = {f.get("concept") for f in use_before}
    assert "current account" in use_concepts, use_before


@pytest.mark.slow
def test_macro_chart_sample_surfaces_membrane_potential_only(tmp_path: Path) -> None:
    var_dir = tmp_path / "var"
    write_macro_chart(var_dir)
    with (var_dir / "macro-chart-phrases.pdf").open("rb") as stream:
        document = ingest(stream)
    report = result_to_dict(analyze(document, AnalysisConfiguration()), document)
    missing = sorted(
        (f for f in report["findings"] if f.get("rule") == "MISSING_EXPLANATION"),
        key=lambda row: float(row.get("evidence_score") or 0.0),
        reverse=True,
    )
    assert [f.get("concept") for f in missing] == ["membrane potential"]
    banned = ("tradeoff", "horizontal axis")
    assert not any(
        phrase in (f.get("concept") or "").lower() for f in missing for phrase in banned
    )


@pytest.mark.slow
def test_macro_openstax_walkthrough_author_ready_top_lists(tmp_path: Path) -> None:
    var_dir = tmp_path / "var"
    write_macro_walkthrough(var_dir)
    with (var_dir / "macro-openstax-walkthrough.pdf").open("rb") as stream:
        document = ingest(stream)
    report = result_to_dict(analyze(document, AnalysisConfiguration()), document)
    missing = sorted(
        (f for f in report["findings"] if f.get("rule") == "MISSING_EXPLANATION"),
        key=lambda row: float(row.get("evidence_score") or 0.0),
        reverse=True,
    )[:30]
    use_before = sorted(
        (f for f in report["findings"] if f.get("rule") == "USE_BEFORE_EXPLANATION"),
        key=lambda row: float(row.get("evidence_score") or 0.0),
        reverse=True,
    )[:15]
    missing_names = [f.get("concept") for f in missing]
    assert "liquidity trap" in missing_names
    assert "automatic stabilizer" in missing_names
    assert "forward guidance" in missing_names
    assert "primary deficit" in missing_names
    assert "sovereign risk" in missing_names
    if "primary deficit" in missing_names and "external imbalance" in missing_names:
        assert missing_names.index("primary deficit") < missing_names.index("external imbalance")
    use_names = [f.get("concept") for f in use_before]
    assert "fiscal multiplier" in use_names
    assert "current account" in use_names
    assert "quantitative easing" in use_names
    banned = (
        "tradeoff",
        "horizontal axis",
        "united state",
        "central banker",
        "economist",
        "policymaker",
    )
    assert not any(
        banned_phrase in (name or "").lower()
        for name in missing_names
        for banned_phrase in banned
    )


@pytest.mark.slow
def test_quality_check_cli_runs_evaluate_and_exits_zero(tmp_path: Path) -> None:
    var_dir = tmp_path / "var"
    assert (
        main(
            [
                "quality-check",
                "--var-dir",
                str(var_dir),
                "--generate-benchmark",
                "--analyze-samples",
            ]
        )
        == EXIT_OK
    )
    assert (var_dir / "evaluate.json").is_file()
    assert (var_dir / "quality-check.json").is_file()
    summary = json.loads((var_dir / "quality-check.json").read_text(encoding="utf-8"))
    assert summary["gates"]["passed"] is True


def test_diagnose_cli_writes_json(tmp_path: Path) -> None:
    source = tmp_path / "report.json"
    source.write_text(json.dumps(_minimal_report()), encoding="utf-8")
    output = tmp_path / "out.json"
    assert main(["diagnose", str(source), "--output", str(output)]) == EXIT_OK
    assert "summary" in json.loads(output.read_text(encoding="utf-8"))

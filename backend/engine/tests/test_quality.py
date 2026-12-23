import json
from pathlib import Path

import pytest

from engine.cli import EXIT_OK, main
from engine.quality.diagnose import diagnose_report
from engine.quality.gates import QualityGates, check_gates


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
    kinds = {
        pattern["kind"]
        for item in diagnosis["flags"]
        for pattern in item["patterns"]
    }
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

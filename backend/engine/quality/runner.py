"""Run evaluate, optional sample analysis, and gate checks for coordinator loops."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from engine.analysis.configuration import AnalysisConfiguration
from engine.analysis.pipeline import analyze
from engine.analysis.report import result_to_dict
from engine.evaluation.runner import DEFAULT_FIXTURES, evaluate
from engine.ingestion.pipeline import ingest
from engine.quality.diagnose import diagnose_report
from engine.quality.gates import QualityGates, check_gates


def default_sample_paths(var_dir: Path) -> list[Path]:
    candidates = [
        var_dir / "benchmark-book.pdf",
        var_dir / "benchmark-book.docx",
    ]
    return [path for path in candidates if path.is_file()]


def write_sample_reports(
    sources: list[Path],
    output_dir: Path,
    *,
    config: AnalysisConfiguration | None = None,
) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    config = config or AnalysisConfiguration()
    written: list[Path] = []
    for source in sources:
        with source.open("rb") as stream:
            document = ingest(stream)
        report = result_to_dict(analyze(document, config), document)
        kind = source.suffix.lstrip(".").lower() or "bin"
        target = output_dir / f"{source.stem}.{kind}.analysis.json"
        target.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n")
        written.append(target)
    return written


def run_quality_loop(
    *,
    fixtures: Path = DEFAULT_FIXTURES,
    sample_reports: list[Path] | None = None,
    gates: QualityGates | None = None,
    evaluation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate fixtures, diagnose sample JSON reports, and aggregate gate results."""
    gates = gates or QualityGates()
    if evaluation is None:
        evaluation = evaluate(fixtures)
    diagnoses: list[dict[str, Any]] = []
    for path in sample_reports or []:
        report = json.loads(path.read_text(encoding="utf-8"))
        diagnoses.append(
            diagnose_report(
                report,
                label=path.stem,
                missing_explanation_top_n=gates.missing_explanation_top_n,
            )
        )
    gate_report = check_gates(evaluation=evaluation, diagnoses=diagnoses, gates=gates)
    return {
        "evaluation": evaluation,
        "diagnoses": diagnoses,
        "gates": gate_report.to_dict(),
        "gates_config": gates.to_dict(),
    }

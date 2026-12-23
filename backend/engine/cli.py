"""Command-line interface for engine subcommands (ingest, analyze, evaluate, and others).

Works without Django, a database, or network access.
"""

import argparse
import json
import logging
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from engine.analysis.configuration import AnalysisConfiguration, ConfigurationError
from engine.ingestion.errors import IngestionError

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_UNPROCESSABLE = 3
EXIT_QUALITY = 4


def _write_json(data: Any, output: Path | None) -> None:
    text = json.dumps(data, indent=2, ensure_ascii=False, default=str)
    if output is None:
        sys.stdout.write(text + "\n")
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text + "\n", encoding="utf-8")
        sys.stderr.write(f"Wrote {output}\n")


def _load_configuration(path: Path | None) -> AnalysisConfiguration:
    if path is None:
        return AnalysisConfiguration()
    return AnalysisConfiguration.from_dict(json.loads(path.read_text(encoding="utf-8")))


def _ingest(path: Path) -> Any:
    from engine.ingestion.pipeline import ingest  # noqa: PLC0415 - keep --help fast

    with path.open("rb") as stream:
        return ingest(stream)


def cmd_ingest(args: argparse.Namespace) -> int:
    document = _ingest(args.file)
    if args.json:
        _write_json(
            {
                "title": document.title,
                "format": document.format.value,
                "language": document.language,
                "pages": document.page_count,
                "words": document.word_count,
                "warnings": [warning.to_dict() for warning in document.warnings],
                "statistics": dict(document.statistics),
                "sections": [
                    {
                        "index": s.index,
                        "parent": s.parent_index,
                        "number": s.number,
                        "heading": s.heading,
                        "kind": s.kind.value,
                        "pages": [s.start_page, s.end_page],
                        "words": s.word_count,
                    }
                    for s in document.sections
                ],
            },
            args.output,
        )
        return EXIT_OK
    print(
        f"{document.title or args.file.name}: {document.format.value}, "
        f"{document.page_count or '?'} pages, {document.word_count} words, "
        f"language={document.language}"
    )
    for warning in document.warnings:
        print(f"  warning {warning.code}: {warning.message}")
    for section in document.sections:
        print(
            f"{'  ' * section.depth}- [{section.kind.value}] {section.heading} "
            f"({section.word_count} words)"
        )
    return EXIT_OK


def cmd_walkthrough(args: argparse.Namespace) -> int:
    from engine.analysis.pipeline import analyze  # noqa: PLC0415
    from engine.analysis.report import result_to_dict  # noqa: PLC0415
    from engine.analysis.walkthrough import (  # noqa: PLC0415
        WalkthroughError,
        load_report,
        write_walkthrough,
    )

    source: Path = args.file
    try:
        if source.suffix.lower() == ".json":
            if args.config or args.scoring:
                raise WalkthroughError(
                    "--config and --scoring apply when the input is a PDF or DOCX."
                )
            report = load_report(source)
        else:
            config = _load_configuration(args.config)
            if args.scoring:
                config = AnalysisConfiguration.from_dict(
                    {**config.to_dict(), "scoring_method": args.scoring}
                )
            document = _ingest(source)
            report = result_to_dict(analyze(document, config), document)
        output = args.output or _default_walkthrough_path(source)
        write_walkthrough(report, output)
    except WalkthroughError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return EXIT_USAGE
    sys.stderr.write(f"Wrote {output}\nOpen {output.resolve()}\n")
    return EXIT_OK


def _default_walkthrough_path(source: Path) -> Path:
    if source.suffix.lower() == ".json":
        return source.with_name(f"{source.stem}.walkthrough.html")
    return source.with_suffix(".walkthrough.html")


def cmd_analyze(args: argparse.Namespace) -> int:
    from engine.analysis.pipeline import analyze  # noqa: PLC0415
    from engine.analysis.report import result_to_dict  # noqa: PLC0415

    config = _load_configuration(args.config)
    if args.scoring:
        config = AnalysisConfiguration.from_dict(
            {**config.to_dict(), "scoring_method": args.scoring}
        )
    document = _ingest(args.file)
    result = analyze(document, config)
    report = result_to_dict(result, document)
    if args.json or args.output:
        _write_json(report, args.output)
        return EXIT_OK

    stats = result.statistics
    print(
        f"{document.title or args.file.name}: {stats['words']} words, "
        f"{stats['concepts']} concepts, {stats['findings']} findings, "
        f"book burden ({config.scoring_method}) = {result.book_burden:.2f}"
    )
    print("\nHighest-burden sections:")
    for entry in report["sections"][: args.top]:
        section = entry["section"]
        print(f"  #{entry['rank']:<3} {entry['score']:>12.3f}  {section['heading']}")
    print("\nFindings:")
    for finding in report["findings"][: args.top]:
        where = finding["section"]["heading"] if finding["section"] else "document"
        print(
            f"  [{finding['severity']:<6}] {finding['evidence_score']:.2f} "
            f"{finding['title']}  ({where})"
        )
    if len(report["findings"]) > args.top:
        print(f"  ... {len(report['findings']) - args.top} more (use --json for all)")
    return EXIT_OK


def cmd_evaluate(args: argparse.Namespace) -> int:
    from engine.evaluation.metrics import compare  # noqa: PLC0415
    from engine.evaluation.runner import DEFAULT_FIXTURES, evaluate  # noqa: PLC0415

    report = evaluate(args.fixtures or DEFAULT_FIXTURES)
    if args.compare:
        previous = json.loads(args.compare.read_text(encoding="utf-8"))
        report["comparison"] = compare(previous, report)
    if args.output:
        _write_json(report, args.output)
    print(
        f"Evaluated {report['fixtures']} fixtures with engine {report['engine_version']} "
        f"({report['seconds']}s)"
    )
    print(f"{'rule':<28}{'TP':>4}{'FP':>4}{'FN':>4}{'precision':>11}{'recall':>8}{'F1':>7}")
    for rule, metrics in [*report["per_rule"].items(), ("micro", report["micro"])]:

        def show(value: float | None) -> str:
            return "-" if value is None else f"{value:.3f}"

        print(
            f"{rule:<28}{metrics['true_positives']:>4}{metrics['false_positives']:>4}"
            f"{metrics['false_negatives']:>4}{show(metrics['precision']):>11}"
            f"{show(metrics['recall']):>8}{show(metrics['f1']):>7}"
        )
    return EXIT_OK


def cmd_diagnose(args: argparse.Namespace) -> int:
    from engine.quality.diagnose import diagnose_report  # noqa: PLC0415

    payload = json.loads(args.file.read_text(encoding="utf-8"))
    report = diagnose_report(
        payload,
        label=args.label or args.file.stem,
        missing_explanation_top_n=args.top_missing,
    )
    _write_json(report, args.output)
    if not args.output:
        print(
            f"Flagged {report['summary']['flagged_findings']} / "
            f"{report['summary']['findings']} findings; "
            f"top MISSING_EXPLANATION denylist hits: "
            f"{report['missing_explanation_top']['denylist_hits']}"
        )
    return EXIT_OK


def cmd_quality_check(args: argparse.Namespace) -> int:
    from engine.quality.gates import QualityGates  # noqa: PLC0415
    from engine.quality.runner import (  # noqa: PLC0415
        ensure_sample_sources,
        run_quality_loop,
        write_sample_reports,
    )

    gates = QualityGates(
        missing_explanation_top_n=args.top_missing,
        max_denylist_hits_in_top_missing=args.max_denylist_hits,
        max_high_severity_flags_in_top_missing=args.max_high_flags,
    )
    var_dir = args.var_dir
    sample_paths = list(args.samples or [])
    if args.analyze_samples:
        if not sample_paths:
            sample_paths = ensure_sample_sources(
                var_dir, generate_benchmark=args.generate_benchmark
            )
        if sample_paths:
            config = _load_configuration(args.config)
            written = write_sample_reports(sample_paths, var_dir / "analysis", config=config)
            analysis_dir = var_dir / "analysis"
            sys.stderr.write(f"Wrote {len(written)} analysis report(s) under {analysis_dir}\n")
            sample_paths = written
    elif not sample_paths:
        sample_paths = [
            path for path in (var_dir / "analysis").glob("*.analysis.json") if path.is_file()
        ]

    evaluation_path = args.evaluate_output or (var_dir / "evaluate.json")
    from engine.evaluation.runner import DEFAULT_FIXTURES  # noqa: PLC0415

    fixtures = args.fixtures or DEFAULT_FIXTURES
    if args.skip_evaluate and evaluation_path.is_file():
        evaluation = json.loads(evaluation_path.read_text(encoding="utf-8"))
        result = run_quality_loop(
            fixtures=fixtures,
            sample_reports=sample_paths,
            gates=gates,
            evaluation=evaluation,
        )
    else:
        result = run_quality_loop(
            fixtures=fixtures,
            sample_reports=sample_paths,
            gates=gates,
        )
        evaluation_path.parent.mkdir(parents=True, exist_ok=True)
        evaluation_path.write_text(
            json.dumps(result["evaluation"], indent=2, ensure_ascii=False, default=str) + "\n",
            encoding="utf-8",
        )

    diagnose_dir = var_dir / "diagnosis"
    diagnose_dir.mkdir(parents=True, exist_ok=True)
    for diagnosis in result["diagnoses"]:
        label = diagnosis.get("label") or "sample"
        _write_json(diagnosis, diagnose_dir / f"{label}.diagnosis.json")

    summary_path = args.output or (var_dir / "quality-check.json")
    _write_json(
        {
            "gates": result["gates"],
            "gates_config": result["gates_config"],
            "evaluation_fixture_count": result["evaluation"]["fixtures"],
            "diagnosis_labels": [item.get("label") for item in result["diagnoses"]],
        },
        summary_path,
    )

    passed = bool(result["gates"]["passed"])
    if not args.output:
        status = "PASS" if passed else "FAIL"
        print(f"Quality gates: {status}")
        for check in result["gates"]["checks"]:
            line = (
                f"  [{check['status'].upper()}] {check['name']}: "
                f"{check['detail']} ({check['measured']})"
            )
            print(line)
    return EXIT_OK if passed else EXIT_QUALITY


def cmd_hillclimb(args: argparse.Namespace) -> int:
    """Single coordinator iteration: test, evaluate, quality-check with bundled samples."""
    backend = Path(__file__).resolve().parents[1]
    steps: list[tuple[str, list[str]]] = [
        ("pytest", ["uv", "run", "pytest", "engine/tests", "-q"]),
        ("evaluate", ["uv", "run", "python", "-m", "engine", "evaluate"]),
        (
            "quality-check",
            [
                "uv",
                "run",
                "python",
                "-m",
                "engine",
                "quality-check",
                "--var-dir",
                str(args.var_dir),
                "--generate-benchmark",
                "--analyze-samples",
            ],
        ),
    ]
    for label, command in steps:
        if args.verbose:
            sys.stderr.write(f"hillclimb: {label}\n")
        result = subprocess.run(command, cwd=backend, check=False)  # noqa: S603
        if result.returncode != 0:
            return result.returncode if label != "quality-check" else EXIT_QUALITY
    return EXIT_OK


def cmd_benchmark(args: argparse.Namespace) -> int:
    from engine.benchmark import run_benchmark  # noqa: PLC0415

    report = run_benchmark(
        args.file,
        repeat=args.repeat,
        config=_load_configuration(args.config),
        measure_memory=not args.no_memory,
    )
    _write_json(report, args.output)
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:  # noqa: PLR0915
    parser = argparse.ArgumentParser(prog="python -m engine", description=__doc__)
    parser.add_argument("-v", "--verbose", action="store_true", help="Log progress to stderr.")
    commands = parser.add_subparsers(dest="command", required=True)

    ingest = commands.add_parser("ingest", help="Extract structure from a PDF or DOCX file.")
    ingest.add_argument("file", type=Path)
    ingest.add_argument("--json", action="store_true")
    ingest.add_argument("--output", type=Path)
    ingest.set_defaults(handler=cmd_ingest)

    analyze = commands.add_parser("analyze", help="Ingest and analyze comprehension burden.")
    analyze.add_argument("file", type=Path)
    analyze.add_argument("--config", type=Path, help="JSON file with configuration overrides.")
    analyze.add_argument("--scoring", choices=["agrawal2012", "baseline"])
    analyze.add_argument("--json", action="store_true", help="Print the full JSON report.")
    analyze.add_argument("--output", type=Path, help="Write the full JSON report to a file.")
    analyze.add_argument("--top", type=int, default=15)
    analyze.set_defaults(handler=cmd_analyze)

    walkthrough = commands.add_parser(
        "walkthrough",
        help="Write a self-contained HTML walkthrough of an analysis.",
    )
    walkthrough.add_argument("file", type=Path, help="PDF, DOCX, or an analysis JSON report.")
    walkthrough.add_argument("--config", type=Path, help="JSON file with configuration overrides.")
    walkthrough.add_argument("--scoring", choices=["agrawal2012", "baseline"])
    walkthrough.add_argument("--output", type=Path, help="HTML file to write.")
    walkthrough.set_defaults(handler=cmd_walkthrough)

    evaluate = commands.add_parser("evaluate", help="Score rules on labelled fixtures.")
    evaluate.add_argument("--fixtures", type=Path)
    evaluate.add_argument("--output", type=Path)
    evaluate.add_argument("--compare", type=Path, help="Previous report to diff against.")
    evaluate.set_defaults(handler=cmd_evaluate)

    benchmark = commands.add_parser("benchmark", help="Measure runtime and memory on a file.")
    benchmark.add_argument("file", type=Path)
    benchmark.add_argument("--repeat", type=int, default=3)
    benchmark.add_argument("--config", type=Path)
    benchmark.add_argument("--no-memory", action="store_true")
    benchmark.add_argument("--output", type=Path)
    benchmark.set_defaults(handler=cmd_benchmark)

    diagnose = commands.add_parser(
        "diagnose",
        help="Heuristic false-positive scan of an analysis JSON report.",
    )
    diagnose.add_argument("file", type=Path, help="Analysis JSON from ``engine analyze --output``.")
    diagnose.add_argument("--output", type=Path, help="Write diagnosis JSON to a file.")
    diagnose.add_argument("--label", help="Label used in gate check names.")
    diagnose.add_argument("--top-missing", type=int, default=20)
    diagnose.set_defaults(handler=cmd_diagnose)

    quality = commands.add_parser(
        "quality-check",
        help="Run fixture evaluate, diagnose samples, and exit non-zero when gates fail.",
    )
    quality.add_argument(
        "--var-dir",
        type=Path,
        default=Path("var"),
        help="Directory for evaluate.json, analysis/, and diagnosis/ artifacts.",
    )
    quality.add_argument("--fixtures", type=Path, help="Labelled fixture directory for evaluate.")
    quality.add_argument(
        "--samples",
        type=Path,
        nargs="*",
        help="Analysis JSON paths (or source PDF/DOCX when --analyze-samples is set).",
    )
    quality.add_argument(
        "--analyze-samples",
        action="store_true",
        help="Run analyze on bundled samples and write JSON under var-dir/analysis/.",
    )
    quality.add_argument(
        "--generate-benchmark",
        action="store_true",
        help="Build synthetic benchmark-book PDF/DOCX in var-dir when samples are missing.",
    )
    quality.add_argument(
        "--config", type=Path, help="Analysis configuration for --analyze-samples."
    )
    quality.add_argument(
        "--output",
        type=Path,
        help="Summary JSON path (default var-dir/quality-check.json).",
    )
    quality.add_argument("--evaluate-output", type=Path, help="Where to write evaluate.json.")
    quality.add_argument(
        "--skip-evaluate", action="store_true", help="Reuse existing evaluate-output."
    )
    quality.add_argument("--top-missing", type=int, default=20)
    quality.add_argument("--max-denylist-hits", type=int, default=0)
    quality.add_argument("--max-high-flags", type=int, default=2)
    quality.set_defaults(handler=cmd_quality_check)

    hillclimb = commands.add_parser(
        "hillclimb",
        help="Run pytest, evaluate, and quality-check (one hillclimb iteration).",
    )
    hillclimb.add_argument(
        "--var-dir",
        type=Path,
        default=Path("var"),
        help="Directory for quality-check artifacts.",
    )
    hillclimb.set_defaults(handler=cmd_hillclimb)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    try:
        return int(args.handler(args))
    except IngestionError as exc:
        sys.stderr.write(f"error: {exc.code}: {exc}\n")
        return EXIT_UNPROCESSABLE
    except ConfigurationError as exc:
        sys.stderr.write(f"error: {exc}: {json.dumps(exc.errors)}\n")
        return EXIT_USAGE
    except FileNotFoundError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return EXIT_USAGE

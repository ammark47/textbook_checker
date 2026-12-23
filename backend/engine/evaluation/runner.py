"""Run the analysis over every synthetic fixture and score it."""

import time
from pathlib import Path
from typing import Any

from engine.analysis import ENGINE_VERSION
from engine.analysis.annotation import model_version
from engine.analysis.configuration import AnalysisConfiguration
from engine.analysis.pipeline import analyze
from engine.evaluation.fixtures import load_books, to_ingested_document
from engine.evaluation.metrics import aggregate, score_fixture

DEFAULT_FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "synthetic"


def evaluate(fixtures: Path = DEFAULT_FIXTURES, *, nlp: Any = None) -> dict[str, Any]:
    books = load_books(fixtures)
    if not books:
        raise FileNotFoundError(f"No *.toml fixtures found in {fixtures}.")
    started = time.perf_counter()
    outcomes = []
    for book in books:
        document = to_ingested_document(book)
        result = analyze(document, AnalysisConfiguration.from_dict(book.configuration), nlp=nlp)
        outcomes.append(score_fixture(book, document, result))
    per_rule, micro = aggregate(outcomes)
    return {
        "engine_version": ENGINE_VERSION,
        "model_version": model_version(),
        "fixtures": len(books),
        "seconds": round(time.perf_counter() - started, 3),
        "per_rule": {rule: metrics.to_dict() for rule, metrics in per_rule.items()},
        "micro": micro.to_dict(),
        "details": [outcome.to_dict() for outcome in outcomes],
    }

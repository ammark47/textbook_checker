from collections.abc import Callable
from typing import Any

import pytest

from engine.analysis.configuration import AnalysisConfiguration
from engine.analysis.pipeline import analyze
from engine.analysis.schemas import AnalysisResult, Concept, Occurrence
from engine.evaluation.fixtures import to_ingested_document
from engine.ingestion.schemas import IngestedDocument
from engine.tests.fixtures.builders import book

type Section = tuple[str, int, list[str]]
type Analyzer = Callable[..., tuple[IngestedDocument, AnalysisResult]]


@pytest.fixture(scope="session")
def run_analysis(nlp: Any) -> Analyzer:
    def run(*sections: Section, **config: Any) -> tuple[IngestedDocument, AnalysisResult]:
        document = to_ingested_document(book(*sections))
        return document, analyze(document, AnalysisConfiguration.from_dict(config), nlp=nlp)

    return run


def concept(result: AnalysisResult, name: str) -> Concept:
    matches = [c for c in result.concepts if c.normalized_name == name]
    assert matches, f"{name!r} not in {[c.normalized_name for c in result.concepts]}"
    return matches[0]


def occurrences_of(result: AnalysisResult, name: str) -> list[Occurrence]:
    index = concept(result, name).index
    return [o for o in result.occurrences if o.concept == index]

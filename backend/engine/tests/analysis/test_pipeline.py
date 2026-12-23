from typing import Any

import networkx as nx
import pytest

from engine.analysis.configuration import AnalysisConfiguration
from engine.analysis.pipeline import analyze
from engine.analysis.report import result_to_dict
from engine.analysis.schemas import AnalysisResult, DependencyStatus, RelationType
from engine.ingestion.schemas import IngestedDocument
from engine.tests.analysis.conftest import Analyzer, concept

type Outcome = tuple[IngestedDocument, AnalysisResult]

BOOK = (
    (
        "Chapter 1 Vectors",
        1,
        [
            "A vector is defined as an element of a vector space. Every eigenvalue of a "
            "matrix acts on a vector. A matrix maps each vector to another vector.",
            "Recall that a matrix was explained earlier. See Section 4.7 for proofs.",
        ],
    ),
    (
        "Chapter 2 Matrices",
        1,
        [
            "A matrix is defined as a rectangular array of numbers. Each matrix acts on a "
            "vector, and a matrix product combines two matrix maps.",
            "The matrix of a rotation preserves each vector length.",
        ],
    ),
    (
        "Chapter 3 Eigenvalues",
        1,
        [
            "An eigenvalue is defined as a scalar by which a matrix stretches an "
            "eigenvector. An eigenvector is defined in terms of an eigenvalue.",
            "Every eigenvalue of a matrix solves the characteristic equation. "
            "Each eigenvalue pairs with an eigenvector of the matrix.",
        ],
    ),
)


@pytest.fixture(scope="module")
def outcome(run_analysis: Analyzer) -> Outcome:
    return run_analysis(*BOOK)


def test_expected_findings(outcome: Outcome) -> None:
    _, result = outcome
    found = {(f.rule, f.concept) for f in result.findings}
    eigenvalue = concept(result, "eigenvalue").index
    matrix = concept(result, "matrix").index

    assert ("USE_BEFORE_EXPLANATION", eigenvalue) in found
    assert ("USE_BEFORE_EXPLANATION", matrix) in found
    assert ("UNRESOLVED_BACK_REFERENCE", matrix) in found
    assert any(f.rule == "BROKEN_SECTION_REFERENCE" and "4.7" in f.title for f in result.findings)
    scores = [f.evidence_score for f in result.findings]
    assert scores == sorted(scores, reverse=True)


def test_burden_identities_and_ranks(outcome: Outcome) -> None:
    _, result = outcome

    assert result.book_burden > 0
    assert sum(c.attributed_burden for c in result.concepts) == pytest.approx(result.book_burden)
    assert sum(s.score for s in result.section_scores) == pytest.approx(result.book_burden)
    assert sum(s.share for s in result.section_scores) == pytest.approx(1.0)
    assert sorted(s.rank for s in result.section_scores) == list(
        range(1, len(result.section_scores) + 1)
    )
    # Concepts used early but explained late make the early chapter the most burdensome.
    assert max(result.section_scores, key=lambda s: s.score).section_index == 0


def test_dependencies_form_a_dag_with_explicit_prerequisites(outcome: Outcome) -> None:
    _, result = outcome
    eigenvalue = concept(result, "eigenvalue").index
    eigenvector = concept(result, "eigenvector").index

    prerequisites = [d for d in result.dependencies if d.relation_type == RelationType.PREREQUISITE]
    assert any(
        d.prerequisite == eigenvalue
        and d.dependent == eigenvector
        and d.status == DependencyStatus.EXPLICIT
        for d in prerequisites
    )
    graph = nx.DiGraph((d.prerequisite, d.dependent) for d in prerequisites)
    assert nx.is_directed_acyclic_graph(graph)
    edges = [(d.prerequisite, d.dependent, d.relation_type) for d in result.dependencies]
    assert len(edges) == len(set(edges))


def test_analysis_is_deterministic(outcome: Outcome, nlp: Any) -> None:
    document, result = outcome

    again = analyze(document, AnalysisConfiguration(), nlp=nlp)

    def stable(report: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in report.items() if key != "statistics"}

    assert stable(result_to_dict(again, document)) == stable(result_to_dict(result, document))


def test_assumed_knowledge_removes_burden_and_findings(run_analysis: Analyzer) -> None:
    _, result = run_analysis(*BOOK, assumed_knowledge=["matrix"])
    matrix = concept(result, "matrix")

    assert matrix.attributed_burden == 0
    assert not [f for f in result.findings if f.concept == matrix.index]


def test_only_enabled_rules_run(run_analysis: Analyzer) -> None:
    _, result = run_analysis(*BOOK, enabled_rules=["BROKEN_SECTION_REFERENCE"])

    assert result.findings
    assert {f.rule for f in result.findings} == {"BROKEN_SECTION_REFERENCE"}


def test_key_section_ignores_answer_key_apparatus(run_analysis: Analyzer) -> None:
    document, result = run_analysis(
        (
            "Chapter 1 Markets",
            1,
            [
                "Supply is the quantity sellers offer. Supply and demand interact in markets.",
                "Each supply curve slopes upward. Supply responds when the price changes.",
            ],
        ),
        (
            "Chapter 2 Supply",
            1,
            [
                "Supply is defined as the quantity of a good sellers are willing to offer.",
                "Market supply adds each individual supply.",
            ],
        ),
        (
            "Answer Key",
            1,
            [
                "Chapter 1",
                "Supply supply supply supply supply supply supply supply supply supply.",
            ],
        ),
    )

    supply = concept(result, "supply")
    answer_key = next(
        section.index for section in document.sections if section.heading == "Answer Key"
    )
    assert supply.key_section is not None
    assert supply.key_section != answer_key
    scores = {score.section_index: score.score for score in result.section_scores}
    assert scores[answer_key] == 0
    ranked = sorted(result.section_scores, key=lambda score: score.rank)
    assert ranked[0].section_index != answer_key


def test_scoring_method_selects_headline_score(run_analysis: Analyzer) -> None:
    _, agrawal = run_analysis(*BOOK)
    _, baseline = run_analysis(*BOOK, scoring_method="baseline")

    assert agrawal.book_burden == agrawal.statistics["book_burden"]["agrawal2012"]
    assert baseline.book_burden == baseline.statistics["book_burden"]["baseline"]
    assert all(0.0 <= s.score <= 1.0 for s in baseline.section_scores)
    assert "agrawal2012" in baseline.section_scores[0].components

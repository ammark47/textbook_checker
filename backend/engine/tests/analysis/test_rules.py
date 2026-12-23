from engine.analysis.rules import severity_for
from engine.analysis.schemas import AnalysisResult, EvidenceBasis, Severity
from engine.tests.analysis.conftest import Analyzer, concept


def rules_found(result: AnalysisResult, rule: str) -> list[str]:
    return [
        result.concepts[f.concept].normalized_name if f.concept is not None else f.title
        for f in result.findings
        if f.rule == rule
    ]


def test_severity_bands() -> None:
    assert [severity_for(s) for s in (0.9, 0.6, 0.3, 0.1)] == [
        Severity.HIGH,
        Severity.MEDIUM,
        Severity.LOW,
        Severity.INFO,
    ]


def test_use_before_explanation_ignores_nearby_use_in_same_section(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 Graphs",
            1,
            [
                "Every graph has a vertex set. A graph is defined as a set of vertices with "
                "edges between them. Each graph can be drawn on paper.",
            ],
        ),
    )

    assert "graph" not in rules_found(result, "USE_BEFORE_EXPLANATION")


def test_use_before_explanation_evidence_is_typed(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        ("Chapter 1 Maps", 1, ["Every eigenvalue matters. An eigenvalue appears again."]),
        ("Chapter 2 Spectra", 1, ["An eigenvalue is defined as a scale factor of a map."]),
    )

    finding = next(f for f in result.findings if f.rule == "USE_BEFORE_EXPLANATION")
    bases = {e.kind: e.basis for e in finding.evidence}
    assert bases["use_before_explanation"] == EvidenceBasis.OBSERVED
    assert bases["first_explanation"] == EvidenceBasis.HEURISTIC
    assert bases["distance"] == EvidenceBasis.INFERRED
    assert finding.section_index == 0


def test_broken_references_resolve_roman_numerals_and_appendices(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 Basics",
            1,
            ["See Chapter II, Section 2.1, Appendix A, Chapter 7 and Section 2.9 for details."],
        ),
        ("Chapter 2 More", 1, ["Text of chapter two."]),
        ("2.1 Details", 2, ["Details here."]),
        ("Appendix A Tables", 1, ["Tabulated values."]),
    )

    titles = rules_found(result, "BROKEN_SECTION_REFERENCE")
    assert len(titles) == 2
    assert any("Chapter 7" in t for t in titles)
    assert any("Section 2.9" in t for t in titles)


def test_broken_references_are_silent_without_numbered_sections(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        ("Vectors", 1, ["See Section 9.9 for the proofs about each vector."]),
        ("Matrices", 1, ["A matrix is a table of numbers."]),
    )

    assert not rules_found(result, "BROKEN_SECTION_REFERENCE")


def test_back_reference_targets_the_first_concept_after_the_cue(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 Motion",
            1,
            [
                "Velocity is defined as the rate of change of position.",
                "Recall that velocity has a magnitude, unlike the hamiltonian of the system.",
            ],
        ),
        ("Chapter 2 Energy", 1, ["The hamiltonian is defined as the total energy of a system."]),
    )

    assert not rules_found(result, "UNRESOLVED_BACK_REFERENCE")


def test_back_reference_before_explanation_is_reported(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        ("Chapter 1 Motion", 1, ["Recall that the hamiltonian is conserved for closed systems."]),
        ("Chapter 2 Energy", 1, ["The hamiltonian is defined as the total energy of a system."]),
    )

    assert rules_found(result, "UNRESOLVED_BACK_REFERENCE") == ["hamiltonian"]


def test_figure_pointers_are_not_back_references(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 Demand",
            1,
            ["As shown in Figure B10, the hamiltonian of the system stays hidden."],
        ),
        ("Chapter 2 Energy", 1, ["The hamiltonian is defined as the total energy of a system."]),
    )

    assert not rules_found(result, "UNRESOLVED_BACK_REFERENCE")


def test_missing_explanation_skips_familiar_words_and_reports_technical_terms(
    run_analysis: Analyzer,
) -> None:
    sections = [
        (
            f"Chapter {n} Part {n}",
            1,
            [
                "The membrane potential changes with every price signal. The membrane "
                "potential and the price both move. A neuron tracks its membrane potential.",
            ],
        )
        for n in (1, 2)
    ]
    _, result = run_analysis(*sections)

    found = rules_found(result, "MISSING_EXPLANATION")
    assert "membrane potential" in found
    assert "price" not in found


def test_missing_explanation_skips_ordinary_unigrams(run_analysis: Analyzer) -> None:
    sections = [
        (
            f"Chapter {n} Labor",
            1,
            [
                "Each worker supplies labor and each worker earns a wage. "
                "The worker and the wage appear in every market.",
            ],
        )
        for n in (1, 2)
    ]
    _, result = run_analysis(*sections)

    found = rules_found(result, "MISSING_EXPLANATION")
    assert "worker" not in found
    assert "wage" not in found


def test_rules_skip_assumed_knowledge(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        ("Chapter 1 Motion", 1, ["Recall that the hamiltonian is conserved for closed systems."]),
        ("Chapter 2 Energy", 1, ["The hamiltonian is defined as the total energy of a system."]),
        assumed_knowledge=["Hamiltonian"],
    )

    assert concept(result, "hamiltonian").is_assumed
    assert not result.findings

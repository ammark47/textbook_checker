from engine.analysis.termhood import c_value
from engine.tests.analysis.conftest import Analyzer, concept


def test_c_value_penalizes_terms_that_appear_only_inside_longer_terms() -> None:
    independent = c_value(2, 4, [])
    nested = c_value(2, 4, [4])
    assert independent == 4.0
    assert nested == 0.0
    assert c_value(1, 8, []) == 0.0


def test_ordinary_unigrams_are_not_diagnostic(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 Labor",
            1,
            ["Each worker earns a wage. The worker and the wage appear again."],
        ),
        (
            "Chapter 2 Markets",
            1,
            ["The worker returns. The wage is paid at the end of the week."],
        ),
    )

    assert not concept(result, "worker").diagnostic


def test_repeated_multiword_terms_are_diagnostic(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 Cells",
            1,
            [
                "The membrane potential changes. A neuron tracks its membrane potential.",
            ],
        ),
        (
            "Chapter 2 Signals",
            1,
            ["The membrane potential rises. The membrane potential then falls."],
        ),
    )

    scored = concept(result, "membrane potential")
    assert scored.diagnostic
    assert scored.statistics["c_value"] >= 1.0


def test_geographic_place_phrases_from_headings_are_not_diagnostic(
    run_analysis: Analyzer,
) -> None:
    filler = (
        "The United States trades with many partners. Borrowing from abroad finances "
        "investment in the United States."
    )
    _, result = run_analysis(
        ("The United States as a Global Borrower", 1, [filler, filler]),
        ("United States in the Global Economy", 1, [filler, filler]),
        ("Fiscal Policy in the United States", 1, [filler, filler]),
    )

    present = {item.normalized_name for item in result.concepts}
    assert "united state" not in present
    assert not any(
        finding.rule == "MISSING_EXPLANATION" and "United States" in finding.title
        for finding in result.findings
    )


def test_macro_chart_phrases_and_tradeoffs_are_not_diagnostic(run_analysis: Analyzer) -> None:
    body = (
        "Every choice involves a tradeoff between benefits and costs. "
        "Students read the tradeoff on the horizontal axis of the supply and demand graph."
    )
    _, result = run_analysis(
        ("Chapter 1 Overview", 1, [body, body]),
        ("Chapter 2 Models", 1, [body, body]),
        ("Chapter 3 Policy", 1, [body, body]),
    )

    assert not concept(result, "tradeoff").diagnostic
    assert not concept(result, "horizontal axis").diagnostic
    assert not any(
        finding.rule == "MISSING_EXPLANATION"
        and any(
            phrase in finding.title.lower() for phrase in ("tradeoff", "horizontal axis")
        )
        for finding in result.findings
    )


def test_heading_sourced_technical_terms_stay_diagnostic(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        ("From a Model with Two Eigenvalues and One Matrix", 1, []),
        (
            "Chapter 1 Spectra",
            1,
            [
                "Engineers compute an eigenvalue numerically.",
                "The eigenvalue scales a direction in the example.",
            ],
        ),
        (
            "Chapter 2 Matrices",
            1,
            ["Every eigenvalue appears again. The eigenvalue is real here."],
        ),
    )

    assert concept(result, "eigenvalue").diagnostic

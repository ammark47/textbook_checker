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

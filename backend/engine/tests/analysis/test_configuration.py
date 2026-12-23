import pytest

from engine.analysis.configuration import AnalysisConfiguration, ConfigurationError


def test_fingerprint_is_stable_and_ignores_term_order_and_case() -> None:
    first = AnalysisConfiguration(assumed_knowledge=("Matrix", "vector"))
    second = AnalysisConfiguration(assumed_knowledge=("vector", "  matrix "))

    assert first.fingerprint() == second.fingerprint()
    assert len(first.fingerprint()) == 64
    assert first.assumed_knowledge == ("matrix", "vector")


def test_fingerprint_changes_with_any_result_affecting_option() -> None:
    default = AnalysisConfiguration().fingerprint()

    assert AnalysisConfiguration(relatedness_window_words=400).fingerprint() != default
    assert AnalysisConfiguration(scoring_method="baseline").fingerprint() != default


def test_round_trip_through_dict() -> None:
    config = AnalysisConfiguration(excluded_concepts=("foo",), common_word_zipf=5.0)

    assert AnalysisConfiguration.from_dict(config.to_dict()) == config


def test_from_dict_accepts_partial_baseline_weights() -> None:
    config = AnalysisConfiguration.from_dict({"baseline_weights": {"density": 0.5}})

    assert config.baseline_weights.density == 0.5
    assert config.baseline_weights.unexplained == 0.30


@pytest.mark.parametrize(
    ("data", "field"),
    [
        ({"unknown_option": 1}, "unknown_option"),
        ({"relatedness_window_words": "500"}, "relatedness_window_words"),
        ({"relatedness_window_words": True}, "relatedness_window_words"),
        ({"relatedness_window_words": 0}, "relatedness_window_words"),
        ({"scoring_method": "magic"}, "scoring_method"),
        ({"assumed_knowledge": "matrix"}, "assumed_knowledge"),
        ({"assumed_knowledge": [1, 2]}, "assumed_knowledge"),
        ({"baseline_weights": {"density": -1}}, "baseline_weights"),
        ({"baseline_weights": {"nope": 1}}, "baseline_weights.nope"),
    ],
)
def test_from_dict_rejects_invalid_input(data: dict[str, object], field: str) -> None:
    with pytest.raises(ConfigurationError) as excinfo:
        AnalysisConfiguration.from_dict(data)

    assert field in excinfo.value.errors


def test_enabled_rules_are_validated_and_canonically_ordered() -> None:
    config = AnalysisConfiguration.from_dict(
        {"enabled_rules": ["HIGH_CONCEPT_DENSITY", "USE_BEFORE_EXPLANATION"]}
    )

    assert config.enabled_rules == ("USE_BEFORE_EXPLANATION", "HIGH_CONCEPT_DENSITY")
    with pytest.raises(ConfigurationError) as excinfo:
        AnalysisConfiguration.from_dict({"enabled_rules": ["NOT_A_RULE"]})
    assert "NOT_A_RULE" in excinfo.value.errors["enabled_rules"]


def test_integer_values_are_accepted_for_float_options() -> None:
    assert AnalysisConfiguration.from_dict({"common_word_zipf": 5}).common_word_zipf == 5.0

from engine.evaluation.metrics import FixtureOutcome, RuleMetrics, aggregate, compare


def test_metrics_are_undefined_without_data() -> None:
    metrics = RuleMetrics()

    assert (metrics.precision, metrics.recall, metrics.f1) == (None, None, None)


def test_metrics_from_counts() -> None:
    metrics = RuleMetrics(true_positives=3, false_positives=1, false_negatives=2)

    assert metrics.precision == 0.75
    assert metrics.recall == 0.6
    assert metrics.f1 is not None
    assert round(metrics.f1, 4) == 0.6667
    assert RuleMetrics(false_positives=2, false_negatives=1).f1 == 0.0


def test_compare_reports_deltas() -> None:
    before = {"engine_version": "1", "per_rule": {"R": {"precision": 0.5, "recall": None}}}
    after = {"engine_version": "2", "per_rule": {"R": {"precision": 0.75, "recall": 1.0}}}

    diff = compare(before, after)["per_rule"]["R"]

    assert diff["precision"] == {"before": 0.5, "after": 0.75, "change": 0.25}
    assert diff["recall"]["change"] is None


def test_aggregate_sums_per_rule_and_micro() -> None:
    first = FixtureOutcome("a", ("R",), per_rule={"R": RuleMetrics(1, 0, 1)})
    second = FixtureOutcome(
        "b", ("R", "S"), per_rule={"R": RuleMetrics(1, 1, 0), "S": RuleMetrics()}
    )

    per_rule, micro = aggregate([first, second])

    assert (per_rule["R"].true_positives, per_rule["R"].false_positives) == (2, 1)
    assert (micro.true_positives, micro.false_positives, micro.false_negatives) == (2, 1, 1)

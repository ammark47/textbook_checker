import pytest

from engine.analysis.schemas import ExplanationStatus, OccurrenceType
from engine.tests.analysis.conftest import Analyzer, concept, occurrences_of

FILLER = (
    "Later sections use the eigenvalue again. The eigenvalue matters for stability. "
    "Consumption and nominal GDP appear later. Consumption and nominal GDP matter."
)


def first_type(
    run_analysis: Analyzer, sentence: str, concept_name: str = "eigenvalue"
) -> tuple[OccurrenceType, str]:
    _, result = run_analysis(("Chapter 1 Spectra", 1, [sentence, FILLER]))
    first = occurrences_of(result, concept_name)[0]
    return first.occurrence_type, first.detection_method


@pytest.mark.parametrize(
    ("sentence", "expected_type", "method"),
    [
        (
            "An eigenvalue is defined as a scalar that scales an eigenvector.",
            OccurrenceType.DEFINITION,
            "definition_pattern",
        ),
        (
            "Such a scaling factor is called an eigenvalue of the matrix.",
            OccurrenceType.DEFINITION,
            "definition_pattern",
        ),
        (
            "In the next chapter we will study the eigenvalue in depth.",
            OccurrenceType.PREVIEW,
            "preview_cue",
        ),
        (
            "Recall that an eigenvalue scales a direction.",
            OccurrenceType.CROSS_REFERENCE,
            "back_reference_cue",
        ),
        ("Engineers compute an eigenvalue numerically.", OccurrenceType.MENTION, "mention"),
        (
            "An eigenvalue means a scalar that scales an eigenvector.",
            OccurrenceType.DEFINITION,
            "definition_pattern",
        ),
        (
            "Consumption is spending by households on goods and services.",
            OccurrenceType.DEFINITION,
            "copular_definition",
        ),
        (
            "The World Trade Organization (WTO) is committed to lowering barriers to trade.",
            OccurrenceType.DEFINITION,
            "acronym_expansion",
        ),
        (
            "The economy uses investment, I, and government borrowing, where the government "
            "needs to borrow when spending exceeds revenue.",
            OccurrenceType.DEFINITION,
            "exemplifying_relative",
        ),
        (
            "Recall that we define nominal GDP as the market value of output.",
            OccurrenceType.DEFINITION,
            "definition_pattern",
        ),
    ],
)
def test_sentence_cues(
    run_analysis: Analyzer, sentence: str, expected_type: OccurrenceType, method: str
) -> None:
    concept_name = "eigenvalue"
    if "Consumption" in sentence:
        concept_name = "consumption"
    elif "nominal GDP" in sentence:
        concept_name = "nominal gdp"
    elif "WTO" in sentence:
        concept_name = "wto"
    elif "government borrowing" in sentence:
        concept_name = "government borrowing"
    assert first_type(run_analysis, sentence, concept_name) == (expected_type, method)


def test_numeric_labels_names_and_called_predicates_are_not_definitions(
    run_analysis: Analyzer,
) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 Labels",
            1,
            [
                "World - 0.0%",
                "The United States is a large country economically speaking.",
                "What a buyer pays for a unit of the specific good or service is called price.",
                "The quantity demanded rises when price falls.",
                FILLER,
            ],
        ),
    )

    present = {item.normalized_name for item in result.concepts}
    for name in ("world", "united state", "service", "quantity"):
        if name in present:
            assert all(
                occurrence.occurrence_type != OccurrenceType.DEFINITION
                for occurrence in occurrences_of(result, name)
            )
    assert "price" in present
    assert any(
        occurrence.occurrence_type == OccurrenceType.DEFINITION
        for occurrence in occurrences_of(result, "price")
    )


def test_hypothetical_and_renamed_objects_are_not_definitions(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 Cycles",
            1,
            [
                "If we define a recession as a decline in output, the dates still matter.",
                "Using the definition of the unemployment rate, is an increase a bad sign?",
                "We call spending on new capital goods investment expenditure.",
                "The recession and spending levels appear again in the next example.",
                FILLER,
            ],
        ),
    )

    for name in ("recession", "spending", "unemployment rate"):
        if any(item.normalized_name == name for item in result.concepts):
            assert all(
                occurrence.occurrence_type != OccurrenceType.DEFINITION
                for occurrence in occurrences_of(result, name)
            )


def test_naming_a_longer_phrase_does_not_define_the_shorter_noun(
    run_analysis: Analyzer,
) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 Goods",
            1,
            [
                "When income elasticity is negative, we call the good an inferior good.",
                "An inferior good is a good whose demand falls as income rises.",
                "Shoppers still buy the good after the price change. The good remains scarce.",
            ],
        ),
    )

    if any(item.normalized_name == "good" for item in result.concepts):
        assert all(
            occurrence.occurrence_type != OccurrenceType.DEFINITION
            for occurrence in occurrences_of(result, "good")
        )


def test_loose_means_and_embedded_heading_words_are_not_definitions(
    run_analysis: Analyzer,
) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 Demand",
            1,
            [
                "A shift to the right means quantity rises. On the other hand, means of "
                "payment still matter.",
                "The rightward shift and the means of payment appear again.",
            ],
        ),
        (
            "From a Model with Two Eigenvalues and One Matrix",
            2,
            [
                "The model uses two eigenvalues. The model uses two eigenvalues again.",
            ],
        ),
    )

    kinds = [o.occurrence_type for o in occurrences_of(result, "eigenvalue")]
    assert OccurrenceType.EXPLANATION not in kinds
    if any(c.normalized_name == "right" for c in result.concepts):
        assert all(
            o.occurrence_type != OccurrenceType.DEFINITION for o in occurrences_of(result, "right")
        )


def test_headings_explain_and_glossary_headwords_are_distinguished(
    run_analysis: Analyzer,
) -> None:
    _, result = run_analysis(
        ("Chapter 1 Vectors", 1, ["Engineers compute an eigenvalue numerically.", FILLER]),
        ("1.1 Eigenvalue", 2, ["The eigenvalue scales a direction."]),
        ("Glossary", 1, ["Eigenvalue: a scale factor of an eigenvector, not an eigenvalue sum."]),
    )

    kinds = [(o.occurrence_type, o.detection_method) for o in occurrences_of(result, "eigenvalue")]
    assert (OccurrenceType.EXPLANATION, "section_heading") in kinds
    assert (OccurrenceType.GLOSSARY, "glossary_entry") in kinds
    assert (OccurrenceType.GLOSSARY, "glossary_text") in kinds


def test_heading_without_body_use_does_not_explain(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        ("Chapter 1 Spectra", 1, ["Engineers compute an eigenvalue numerically.", FILLER]),
        ("1.1 Eigenvalue", 2, ["This section only names the topic and then changes subject."]),
    )

    kinds = [o.occurrence_type for o in occurrences_of(result, "eigenvalue")]
    assert OccurrenceType.EXPLANATION not in kinds


def test_cross_sentence_definition_uses_the_following_gloss(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 Transport",
            1,
            [
                "Osmosis is defined as follows. "
                "Osmosis is the movement of water across a membrane.",
                FILLER,
            ],
        ),
    )

    first = occurrences_of(result, "osmosis")[0]
    assert first.occurrence_type == OccurrenceType.DEFINITION


def test_index_locator_is_not_an_explanation(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        ("Chapter 1 Spectra", 1, ["Engineers compute an eigenvalue numerically.", FILLER]),
        ("Index", 1, ["eigenvalue 3"]),
    )

    index_hits = [
        occurrence
        for occurrence in occurrences_of(result, "eigenvalue")
        if occurrence.occurrence_type == OccurrenceType.INDEX
    ]
    assert index_hits
    assert all(occurrence.occurrence_type != OccurrenceType.DEFINITION for occurrence in index_hits)
    assert concept(result, "eigenvalue").explanation_status == ExplanationStatus.UNEXPLAINED


def test_definiens_terms_inside_a_definition_are_explained(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        (
            "Chapter 2 Graphs",
            1,
            [
                "A graph is defined as a set of vertices together with edges joining pairs "
                "of vertices.",
                "Every vertex in the graph lies on at least one path.",
            ],
        ),
    )

    assert not any(finding.rule == "MISSING_EXPLANATION" for finding in result.findings)


def test_exercise_sections_classify_as_exercise(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        ("Chapter 1 Spectra", 1, ["An eigenvalue is defined as a scale factor.", FILLER]),
        ("Exercises", 2, ["Exercise 1.1 Compute each eigenvalue of the matrix."]),
    )

    assert occurrences_of(result, "eigenvalue")[-1].occurrence_type == OccurrenceType.EXERCISE

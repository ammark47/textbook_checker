from typing import Any

from engine.analysis.annotation import annotate, normalize_lemma
from engine.analysis.concepts import (
    glossary_headword_span,
    is_familiar_general_english,
    term_keys,
)
from engine.analysis.configuration import AnalysisConfiguration
from engine.analysis.schemas import ExplanationStatus
from engine.evaluation.fixtures import to_ingested_document
from engine.ingestion.schemas import BlockKind
from engine.tests.analysis.conftest import Analyzer, concept
from engine.tests.fixtures.builders import book


def names(result: Any) -> set[str]:
    return {c.normalized_name for c in result.concepts}


def test_extracts_multiword_terms_and_strips_determiners_and_generic_modifiers(
    run_analysis: Analyzer,
) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 Spaces",
            1,
            [
                "A vector space is a set closed under addition. "
                "The following theorem describes every vector space. "
                "A linear combination of vectors stays in the vector space.",
                "Each linear combination uses scalars. The theorem holds for any linear "
                "combination.",
            ],
        ),
    )

    found = names(result)
    assert {"vector space", "linear combination", "theorem"} <= found
    assert not any(name.startswith(("the ", "following ", "a ")) for name in found)


def test_boilerplate_and_very_common_words_are_not_concepts(run_analysis: Analyzer) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 Basics",
            1,
            [
                "In this chapter we spend time on the example of a polynomial. "
                "Each example in this chapter takes time. The polynomial has a degree.",
                "A polynomial of high degree takes more time than an example suggests.",
            ],
        ),
    )

    found = names(result)
    assert "polynomial" in found
    assert {"chapter", "example", "time"}.isdisjoint(found)


def test_glossary_headwords_are_concepts_and_acronyms_become_aliases(
    run_analysis: Analyzer,
) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 Data",
            1,
            [
                "Principal component analysis (PCA) reduces dimensionality. "
                "We apply PCA to the covariance matrix.",
                "PCA keeps the directions of largest variance of the covariance matrix.",
            ],
        ),
        ("Glossary", 1, ["Eigenbasis: a basis made of eigenvectors."]),
    )

    pca = concept(result, "principal component analysis")
    assert "pca" in pca.aliases
    assert pca.occurrence_count >= 3
    assert "glossary" in concept(result, "eigenbasis").sources


def test_excluded_concepts_are_removed_and_assumed_concepts_marked(
    run_analysis: Analyzer,
) -> None:
    paragraphs = [
        "A matrix has rows. A determinant summarizes a matrix. Each matrix has a determinant.",
        "The determinant of a matrix is a scalar.",
    ]
    _, result = run_analysis(
        ("Chapter 1 Matrices", 1, paragraphs),
        assumed_knowledge=["matrices"],
        excluded_concepts=["determinant"],
    )

    assert "determinant" not in names(result)
    matrix = concept(result, "matrix")
    assert matrix.is_assumed
    assert matrix.explanation_status == ExplanationStatus.ASSUMED


def test_term_keys_lemmatize_user_terms(nlp: Any) -> None:
    assert term_keys(["Eigenvalues", "Linear Maps", "  "], nlp) == {"eigenvalue", "linear map"}
    assert term_keys(["taxes", "tax", "taxis"], nlp) == {"tax", "taxi"}
    assert term_keys(["data"], nlp) == {"data"}


def test_normalize_lemma_repairs_taxes_without_collapsing_taxis() -> None:
    assert normalize_lemma("taxes", "taxis") == "tax"
    assert normalize_lemma("tax", "tax") == "tax"
    assert normalize_lemma("taxis", "taxi") == "taxi"
    assert normalize_lemma("axes", "axis") == "axis"
    assert normalize_lemma("goods", "good") == "good"
    assert normalize_lemma("data", "datum") == "data"
    assert normalize_lemma("taxes", "tax") == "tax"


def test_punctuated_and_heading_only_everyday_words_are_not_concepts(
    run_analysis: Analyzer,
) -> None:
    _, result = run_analysis(
        (
            "Chapter 1 People",
            1,
            [
                "People trade goods in markets. On the other hand, a shift to the right means "
                "demand rises. Visit thiswebsite(http://openstax.org/l/demo) for a video.",
                "People still trade goods. The rightward shift and the website video return.",
            ],
        ),
        ("Glossary", 1, ["Good: a tangible item that is useful to people."]),
    )

    found = names(result)
    assert "good" in found
    assert {"people", "hand", "right", "website", "video"}.isdisjoint(found)
    assert not any("(" in name or ")" in name or "/" in name for name in found)


def test_bold_glossary_headword_keeps_the_full_term(nlp: Any) -> None:
    document = to_ingested_document(
        book(
            ("Chapter 1 Markets", 1, ["A labor market matches workers and firms."]),
            ("Key Terms", 1, ["**labor market** the market in which households sell their labor"]),
        )
    )
    entry = next(block for block in document.blocks if block.kind == BlockKind.GLOSSARY_ENTRY)
    annotated = annotate(document, nlp=nlp)
    block = next(item for item in annotated.blocks if item.block.position == entry.position)
    span = glossary_headword_span(block, 5)

    assert span is not None
    assert block.text[block.tokens[span[0]].start : block.tokens[span[1] - 1].end] == "labor market"


def test_familiar_general_english_compounds_and_chart_phrases() -> None:
    config = AnalysisConfiguration()
    assert is_familiar_general_english("tradeoff", config)
    assert is_familiar_general_english("horizontal axis", config)
    assert is_familiar_general_english("vertical axis", config)
    assert is_familiar_general_english("horizontal line", config)
    assert is_familiar_general_english("lower quantity", config)
    assert is_familiar_general_english("output level", config)
    assert is_familiar_general_english("high inflation", config)
    assert not is_familiar_general_english("membrane potential", config)
    assert not is_familiar_general_english("aggregate demand", config)
    assert not is_familiar_general_english("eigenvalue", config)


def test_uncoloned_glossary_headwords_explain_multiword_terms(run_analysis: Analyzer) -> None:
    filler = (
        "The demand curve and monetary policy appear in later examples. "
        "Readers meet the demand curve and monetary policy again."
    )
    _, result = run_analysis(
        ("Chapter 1 Markets", 1, [filler, filler]),
        (
            "Glossary",
            1,
            [
                "Demand curve a graphic representation of price and quantity demanded.",
                "Monetary policy policy that involves altering interest rates.",
                "Supply the relationship between price and quantity supplied.",
            ],
        ),
    )

    assert concept(result, "demand curve").explanation_status == ExplanationStatus.GLOSSARY_ONLY
    assert concept(result, "monetary policy").explanation_status == ExplanationStatus.GLOSSARY_ONLY
    assert concept(result, "supply").explanation_status == ExplanationStatus.GLOSSARY_ONLY

import pytest

from engine.ingestion.normalization import normalize


def test_collapses_whitespace_and_trims() -> None:
    result = normalize("  A  vector\n\tspace  ")

    assert result.text == "A vector space"


def test_dehyphenates_words_broken_across_lines() -> None:
    original = "compre-\nhension burden"
    result = normalize(original)

    assert result.text == "comprehension burden"
    start, end = result.original_span(0, len("comprehension"))
    assert original[start:end] == "compre-\nhension"


def test_keeps_hyphen_before_capitalized_continuation() -> None:
    assert normalize("Euler-\nLagrange").text == "Euler- Lagrange"


def test_replaces_ligatures_and_quotes_with_offset_mapping() -> None:
    original = "\ufb01eld \u201cdefined\u201d"
    result = normalize(original)

    assert result.text == 'field "defined"'
    start, end = result.original_span(
        result.text.index("defined"), result.text.index("defined") + 7
    )
    assert original[start:end] == "defined"
    # Both characters produced by the "fi" ligature map back to the single original character.
    assert result.to_original(0) == result.to_original(1) == 0


def test_removes_soft_hyphens_and_zero_width_characters() -> None:
    assert normalize("eigen\u00advalue\u200b").text == "eigenvalue"


@pytest.mark.parametrize(
    "original",
    ["Plain text.", "Line one\nline two", "  lead and trail  ", "a\u2014b \u2019c\u2019"],
)
def test_every_normalized_character_maps_into_original(original: str) -> None:
    result = normalize(original)

    for offset, char in enumerate(result.text):
        mapped = result.to_original(offset)
        assert 0 <= mapped < len(original)
        if char.isalnum():
            assert original[mapped] == char


def test_empty_input() -> None:
    result = normalize("   \n ")

    assert result.text == ""
    assert result.segments == ()


@pytest.mark.parametrize(
    ("original", "expected"),
    [
        ("(AD)and aggregate supply", "(AD) and aggregate supply"),
        (
            "thiswebsite(http://openstax.org/l/demo)to",
            "thiswebsite (http://openstax.org/l/demo) to",
        ),
        ("see Figure12 and inFigure 3", "see Figure 12 and in Figure 3"),
        ("CHAPTER15 Monetary Policy", "CHAPTER 15 Monetary Policy"),
        ("2.3Confronting Objections", "2.3 Confronting Objections"),
        ("U.S. prices stay unchanged.", "U.S. prices stay unchanged."),
    ],
)
def test_repairs_glued_pdf_tokens(original: str, expected: str) -> None:
    result = normalize(original)

    assert result.text == expected
    for offset, char in enumerate(result.text):
        mapped = result.to_original(offset)
        assert 0 <= mapped < len(original)
        if char.isalnum():
            assert original[mapped] == char

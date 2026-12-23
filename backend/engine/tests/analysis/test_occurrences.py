from engine.analysis.annotation import Token
from engine.analysis.concepts import ConceptEntry
from engine.analysis.occurrences import ConceptMatcher


def tokens(*spec: tuple[str, str, str]) -> list[Token]:
    """Build tokens from (text, lemma, tag) triples."""
    result: list[Token] = []
    offset = 0
    for index, (text, lemma, tag) in enumerate(spec):
        result.append(
            Token(
                text=text,
                lower=text.lower(),
                lemma=lemma,
                tag=tag,
                dep="",
                head=index,
                start=offset,
                end=offset + len(text),
                sentence=0,
                word_index=index,
                is_stop=False,
                is_alpha=text.isalpha(),
            )
        )
        offset += len(text) + 1
    return result


def entry(*words: str) -> ConceptEntry:
    return ConceptEntry(
        key=" ".join(words),
        canonical_name=" ".join(words),
        match_keys=(words,),
        aliases=(),
        sources=frozenset(),
    )


def test_longest_match_wins_and_matches_do_not_overlap() -> None:
    matcher = ConceptMatcher([entry("eigenvalue"), entry("eigenvalue", "decomposition")])
    sentence = tokens(
        ("eigenvalue", "eigenvalue", "NN"),
        ("decompositions", "decomposition", "NNS"),
        ("use", "use", "VBP"),
        ("eigenvalues", "eigenvalue", "NNS"),
    )

    assert list(matcher.find(sentence)) == [(0, 2, 1), (3, 4, 0)]


def test_modifiers_match_surface_form_and_head_matches_lemma() -> None:
    matcher = ConceptMatcher([entry("linear", "combination")])
    sentence = tokens(("Linear", "linear", "JJ"), ("combinations", "combination", "NNS"))

    assert list(matcher.find(sentence)) == [(0, 2, 0)]


def test_verb_readings_are_not_matched() -> None:
    matcher = ConceptMatcher([entry("set")])

    assert list(matcher.find(tokens(("we", "we", "PRP"), ("set", "set", "VBP")))) == []
    assert list(matcher.find(tokens(("a", "a", "DT"), ("set", "set", "NN")))) == [(1, 2, 0)]


def test_aliases_map_to_the_same_concept() -> None:
    pca = ConceptEntry(
        key="principal component analysis",
        canonical_name="principal component analysis",
        match_keys=(("principal", "component", "analysis"), ("pca",)),
        aliases=("pca",),
        sources=frozenset(),
    )

    assert list(ConceptMatcher([pca]).find(tokens(("PCA", "pca", "NNP")))) == [(0, 1, 0)]

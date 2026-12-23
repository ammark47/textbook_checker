from engine.analysis.relations import compute_relations
from engine.analysis.schemas import Occurrence, OccurrenceType


def occ(
    concept: int,
    section: int,
    word: int,
    kind: OccurrenceType = OccurrenceType.MENTION,
) -> Occurrence:
    return Occurrence(
        concept=concept,
        block_position=0,
        section_index=section,
        start=0,
        end=1,
        word_index=word,
        occurrence_type=kind,
        detection_method="test",
        evidence_score=1.0,
    )


def test_related_when_co_occurring_within_window_in_enough_sections() -> None:
    occurrences = [occ(0, 0, 10), occ(1, 0, 400), occ(0, 1, 1000), occ(1, 1, 1100)]

    index = compute_relations(occurrences, 2, window_words=500, min_sections=2)

    assert index.related == (frozenset({1}), frozenset({0}))
    assert index.size(0) == 2  # R(c) includes c itself
    assert index.shared_sections == {(0, 1): 2}


def test_not_related_when_only_one_section_or_outside_window() -> None:
    one_section = [occ(0, 0, 0), occ(1, 0, 5), occ(0, 1, 1000)]
    far_apart = [occ(0, 0, 0), occ(1, 0, 600), occ(0, 1, 1000), occ(1, 1, 1600)]

    for occurrences in (one_section, far_apart):
        index = compute_relations(occurrences, 2, window_words=500, min_sections=2)
        assert index.related == (frozenset(), frozenset())
        assert index.size(1) == 1


def test_glossary_occurrences_do_not_create_relations() -> None:
    kind = OccurrenceType.GLOSSARY
    occurrences = [occ(0, 0, 0, kind), occ(1, 0, 3, kind), occ(0, 1, 9, kind), occ(1, 1, 12, kind)]

    index = compute_relations(occurrences, 2, window_words=500, min_sections=2)

    assert not index.shared_sections


def test_edges_are_ordered_and_limited() -> None:
    occurrences = [
        occ(concept, section, section * 1000 + concept)
        for section in range(3)
        for concept in (0, 1, 2)
        if not (section == 2 and concept == 2)
    ]

    index = compute_relations(occurrences, 3, window_words=500, min_sections=2)

    edges = index.edges()
    assert [(e.first, e.second, e.shared_sections) for e in edges] == [
        (0, 1, 3),
        (0, 2, 2),
        (1, 2, 2),
    ]
    assert len(index.edges(limit=1)) == 1

"""The optimized scorer must equal a literal transcription of Definition 3.5."""

import random
from collections import defaultdict
from collections.abc import Collection

import pytest

from engine.analysis.annotation import AnnotatedDocument
from engine.analysis.configuration import AnalysisConfiguration
from engine.analysis.context import AnalysisContext
from engine.analysis.relations import RelationIndex
from engine.analysis.schemas import Concept, ExplanationStatus
from engine.analysis.scoring.agrawal2012 import Agrawal2012Scorer
from engine.ingestion.schemas import DocumentFormat, IngestedDocument, SectionKind, SectionNode


def make_context(
    frequencies: list[dict[int, int]],
    related: list[set[int]],
    section_count: int,
    assumed: Collection[int] = (),
) -> AnalysisContext:
    sizes = [len(r) + 1 for r in related]
    concepts = []
    for index, frequency in enumerate(frequencies):
        key = min(frequency, key=lambda s: (-frequency[s], s)) if frequency else None
        concepts.append(
            Concept(
                index=index,
                normalized_name=f"c{index}",
                canonical_name=f"c{index}",
                aliases=(),
                sources=frozenset(),
                diagnostic=True,
                occurrence_count=sum(frequency.values()),
                significance=float(frequency[key] * sizes[index]) if key is not None else 0.0,
                key_section=key,
                frequency_by_section=dict(sorted(frequency.items())),
                related_count=len(related[index]),
                explanation_status=(
                    ExplanationStatus.ASSUMED if index in assumed else ExplanationStatus.DEFINED
                ),
                first_occurrence=None,
                first_explanation=None,
                uses_before_explanation=0,
            )
        )
    sections = tuple(
        SectionNode(
            index=i,
            parent_index=None,
            heading=f"S{i}",
            number=str(i + 1),
            kind=SectionKind.CHAPTER,
            depth=0,
            start_page=None,
            end_page=None,
            word_count=0,
        )
        for i in range(section_count)
    )
    document = IngestedDocument(
        format=DocumentFormat.DOCX,
        parser_version="test",
        title=None,
        language="en",
        page_count=None,
        sections=sections,
        blocks=(),
        warnings=(),
        statistics={},
    )
    return AnalysisContext(
        annotated=AnnotatedDocument(document=document, blocks=(), word_count=0, model_version=""),
        config=AnalysisConfiguration(),
        concepts=tuple(concepts),
        occurrences=(),
        relations=RelationIndex(related=tuple(frozenset(r) for r in related), shared_sections={}),
        prerequisites=(),
    )


def brute_force(context: AnalysisContext) -> tuple[dict[int, float], dict[int, float]]:
    sections: dict[int, float] = defaultdict(float)
    burden: dict[int, float] = defaultdict(float)
    for c in context.concepts:
        if c.key_section is None or c.is_assumed:
            continue
        for d in (*context.relations.related[c.index], c.index):
            for i in context.concepts[d].frequency_by_section:
                if i < c.key_section:
                    psi = c.significance  # f = lambda(c, k_c)
                    sections[i] += psi
                    burden[c.index] += psi
    return sections, burden


def random_instance(seed: int) -> AnalysisContext:
    rng = random.Random(seed)
    section_count = rng.randint(1, 8)
    concept_count = rng.randint(1, 12)
    frequencies = [
        {
            s: rng.randint(1, 5)
            for s in rng.sample(range(section_count), rng.randint(1, section_count))
        }
        for _ in range(concept_count)
    ]
    related: list[set[int]] = [set() for _ in range(concept_count)]
    for a in range(concept_count):
        for b in range(a + 1, concept_count):
            if rng.random() < 0.35:
                related[a].add(b)
                related[b].add(a)
    assumed = {c for c in range(concept_count) if rng.random() < 0.1}
    return make_context(frequencies, related, section_count, assumed)


@pytest.mark.parametrize("seed", range(40))
def test_matches_brute_force_definition(seed: int) -> None:
    context = random_instance(seed)

    output = Agrawal2012Scorer().score(context)
    expected_sections, expected_burden = brute_force(context)

    for section in context.sections:
        assert output.section_scores[section.index] == pytest.approx(
            expected_sections.get(section.index, 0.0)
        )
    for c in context.concepts:
        assert output.concept_burden.get(c.index, 0.0) == pytest.approx(
            expected_burden.get(c.index, 0.0)
        )
    # B = sum_c Psi(c) = sum_i Psi~(i)
    assert output.total == pytest.approx(sum(output.concept_burden.values()))


def test_worked_example() -> None:
    # c0 appears in sections 0 and 2 (key section 2); c1 appears in section 0 only.
    # R(c0) = {c0, c1}, so lambda(c0, k) = freq(c0, 2) * |R(c0)| = 3 * 2 = 6.
    context = make_context([{0: 1, 2: 3}, {0: 2}], [{1}, {0}], section_count=3)

    output = Agrawal2012Scorer().score(context)

    # Section 0 holds c0 and c1, both in R(c0) and before k_c0 = 2: 6 + 6.
    # c1's key section is 0, so it burdens nothing.
    assert output.section_scores == {0: 12.0, 1: 0.0, 2: 0.0}
    assert output.concept_burden == {0: 12.0, 1: 0.0}
    assert [item["normalized_name"] for item in output.contributing[0]] == ["c0", "c1"]


def test_assumed_concepts_contribute_no_burden() -> None:
    context = make_context([{0: 1, 2: 3}, {0: 2}], [{1}, {0}], section_count=3, assumed={0})

    assert Agrawal2012Scorer().score(context).total == 0.0

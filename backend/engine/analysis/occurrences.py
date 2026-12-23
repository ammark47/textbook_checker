"""Locate every occurrence of every concept in one linear pass per block.

A trie over normalized word sequences matches the longest concept starting at each token, so
"eigenvalue decomposition" is not also counted as "eigenvalue". Intermediate words match on
their lowercase form and the final word on its lemma, mirroring how concept keys are built.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

from engine.analysis.annotation import AnnotatedBlock, AnnotatedDocument, Token
from engine.analysis.concepts import ConceptEntry
from engine.analysis.explanations import classify, sentence_cues
from engine.analysis.schemas import Occurrence
from engine.ingestion.schemas import BlockKind, SectionKind


@dataclass(slots=True)
class _Node:
    children: dict[str, _Node] = field(default_factory=dict)
    # Concept index for sequences that end at this node with the given final word.
    terminals: dict[str, int] = field(default_factory=dict)


class ConceptMatcher:
    def __init__(self, entries: Sequence[ConceptEntry]) -> None:
        self._root = _Node()
        self._max_words = 1
        for index, entry in enumerate(entries):
            for words in entry.match_keys:
                self._insert(words, index)

    def _insert(self, words: tuple[str, ...], concept: int) -> None:
        node = self._root
        for word in words[:-1]:
            node = node.children.setdefault(word, _Node())
        # The first entry wins on collisions (entries are sorted, so this is deterministic).
        node.terminals.setdefault(words[-1], concept)
        self._max_words = max(self._max_words, len(words))

    def find(
        self,
        tokens: Sequence[Token],
        *,
        allow_verb_head_at: int | None = None,
    ) -> Iterator[tuple[int, int, int]]:
        """Yield non-overlapping ``(first, last, concept)`` token ranges, longest match first."""
        count = len(tokens)
        index = 0
        while index < count:
            node = self._root
            best: tuple[int, int] | None = None
            for position in range(index, min(index + self._max_words, count)):
                token = tokens[position]
                concept = node.terminals.get(token.lemma)
                if concept is None and token.lower != token.lemma:
                    concept = node.terminals.get(token.lower)
                # Concept heads are nouns, but the tagger sometimes mislabels them as adjectives
                # ("the determinant helps"); only verb readings ("we set x") are rejected.
                # Glossary headwords such as "demand curve" are often tagged as verbs.
                verb_head = token.tag.startswith("VB")
                if concept is not None and (not verb_head or allow_verb_head_at == index):
                    best = (position + 1, concept)
                next_node = node.children.get(token.lower)
                if next_node is None:
                    break
                node = next_node
            if best is None:
                index += 1
                continue
            yield index, best[0], best[1]
            index = best[0]


def track_occurrences(
    annotated: AnnotatedDocument, entries: Sequence[ConceptEntry]
) -> list[Occurrence]:
    matcher = ConceptMatcher(entries)
    section_kinds = {section.index: section.kind for section in annotated.document.sections}
    occurrences: list[Occurrence] = []
    for block in annotated.blocks:
        occurrences.extend(_block_occurrences(block, matcher, section_kinds))
    return occurrences


def _block_occurrences(
    block: AnnotatedBlock, matcher: ConceptMatcher, section_kinds: dict[int, SectionKind]
) -> Iterator[Occurrence]:
    if not block.tokens:
        return
    cues = sentence_cues(block)
    section_kind = section_kinds.get(block.block.section_index, SectionKind.SECTION)
    allow_verb_head_at = (
        0
        if block.block.kind == BlockKind.GLOSSARY_ENTRY or section_kind == SectionKind.GLOSSARY
        else None
    )
    for first, last, concept in matcher.find(block.tokens, allow_verb_head_at=allow_verb_head_at):
        classification = classify(block, first, last, cues, section_kind)
        yield Occurrence(
            concept=concept,
            block_position=block.block.position,
            section_index=block.block.section_index,
            start=block.tokens[first].start,
            end=block.tokens[last - 1].end,
            word_index=block.tokens[first].word_index,
            occurrence_type=classification.occurrence_type,
            detection_method=classification.detection_method,
            evidence_score=classification.evidence_score,
        )

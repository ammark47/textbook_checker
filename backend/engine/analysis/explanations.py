"""Classify each concept occurrence: definition, explanation, preview, cross-reference, ...

Only transparent lexical and structural cues are used so every classification can be shown to
an author as evidence. Definition patterns are heuristics (they can be wrong); preview and
back-reference cues are observed phrases.
"""

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace

from engine.analysis.annotation import AnnotatedBlock
from engine.analysis.schemas import Occurrence, OccurrenceType
from engine.ingestion.schemas import BlockKind, SectionKind

# The term appears after a naming cue: "... is called a vector space", "we define the kernel".
_NAMED_AFTER = re.compile(
    r"(?:\bcalled|\bknown as|\btermed|\breferred to as|\bnamed|\bdenoted (?:as|by)"
    r"|\bwe (?:call|define|denote|name)(?: (?:this|these|it|them|such \w+))?(?: as| by)?"
    r"|\bthe (?:term|definition) of|\bthe terms?|\bdefinition:)"
    r"\s*[\"'\u201c(]?\s*(?:(?:an?|the)\s+)?$",
    re.IGNORECASE,
)
# The term is followed by a defining predicate: "A kernel is defined as ...".
# "X is called Y" names Y, not X; that case is handled by ``_NAMED_AFTER``.
_DEFINED_BEFORE = re.compile(
    r"^\s*[\"'\u201d)]?\s*,?\s*(?:"
    r"(?:is|are) (?:defined|said to be|the name)"
    r"|(?:denotes|is a term for|stands for)\b"
    r"|\((?:also )?(?:called|known as|abbreviated)"
    r"|,\s*(?:also )?(?:called|known as)\b)",
    re.IGNORECASE,
)
# "means" / "refers to" count only in a defining frame, not "a shift to the right means".
_MEANS_OR_REFERS = re.compile(r"^\s*(?:means|refers to)\b", re.IGNORECASE)
_BY_WE_MEAN = re.compile(r"^\s*we mean\b", re.IGNORECASE)
_BY_FRAME = re.compile(r"\bby\s+(?:(?:an?|the)\s+)?$", re.IGNORECASE)
_SENTENCE_START = re.compile(r"^\s*(?:(?:an?|the)\s+)?$", re.IGNORECASE)
# "Vector: a quantity with ..." or "Vector - a quantity ..." at the start of a block.
_TERM_COLON = re.compile(r"^\s*(?::|\s[-\u2013\u2014]\s)")
# Long form (ACRONYM) or (ACRONYM) with the expansion immediately before the parenthesis.
_PAREN_ACRONYM = re.compile(r"^\s*\(([A-Z][A-Z0-9]{1,7}s?)\)\s*")
# Navigli-style gloss: the term is unpacked in the same sentence ("..., where ...").
_EXEMPLIFYING_RELATIVE = re.compile(r"^\s*,\s*(?:where|which|when)\b", re.IGNORECASE)
_EXEMPLIFYING_TERM_FRAME = re.compile(r"(?:[:,]|\b(?:and|or)\s*)$", re.IGNORECASE)
_HEADING_SKIP = frozenset(
    {"chapter", "unit", "part", "section", "appendix", "lesson", "module", "subsection"}
)
_HEADING_NUMBER = re.compile(r"^\d+(?:\.\d+)*$")
_DETERMINERS = frozenset({"a", "an", "the", "any", "some", "this", "that", "these", "those"})
_COPULA = frozenset({"is", "are"})
_PROPER_NOUN_TAGS = frozenset({"NNP", "NNPS"})
_TERM_CONTINUATION_TAGS = frozenset({"VBD", "VBN", "POS"})
_COORDINATORS = frozenset({"and", "or"})
_PREPOSITIONS = frozenset({"on", "of", "for", "in", "to", "by", "with", "from", "into", "about"})
_HYPOTHETICAL = re.compile(r"\bif\b", re.IGNORECASE)
_WE_CALL = re.compile(r"\bwe (?:call|define|denote|name)\b", re.IGNORECASE)
_MIN_COLON_DEFINITION_WORDS = 3
_UNFINISHED_DEFINITOR = re.compile(
    r"^\s*(?:is|are)\s+defined\s+as\s+follows\b[:.]?\s*$",
    re.IGNORECASE,
)

_PREVIEW = re.compile(
    r"\b(?:in|later in|throughout) (?:the )?(?:next|following|later|subsequent|coming|"
    r"remaining) (?:chapters?|sections?|units?|parts?)\b"
    r"|\bwe (?:will|shall|'ll) (?:later |soon |eventually )?(?:see|learn|study|discuss|"
    r"introduce|define|explore|meet|encounter|examine|cover|explain)\b"
    r"|\b(?:will|shall) be (?:introduced|defined|discussed|covered|explained|treated|"
    r"studied|developed|examined) (?:later|in|below|shortly)\b"
    r"|\blater in (?:this|the) (?:book|chapter|text|course)\b"
    r"|\b(?:this|the present) (?:chapter|book|unit) (?:will )?(?:introduces?|covers?|"
    r"presents?|discuss(?:es)?|explores?)\b",
    re.IGNORECASE,
)
BACK_REFERENCE = re.compile(
    r"\brecall (?:that|from|the|how)\b"
    r"|\bremember (?:that|from)\b"
    r"|\bas (?:we )?(?:have )?(?:discussed|described|explained|defined|introduced|shown|seen|"
    r"noted|mentioned|learned|established) (?:earlier|previously|before|above)\b"
    r"|\bas (?:we )?(?:have )?(?:discussed|described|explained|defined|introduced|"
    r"noted|mentioned|learned|established) in (?:the )?(?:previous |preceding |earlier )?"
    r"(?:chapter|section|unit|part|appendix)\b"
    r"|\bas we (?:saw|have seen|learned|have learned|discussed|have discussed)\b"
    r"|\bpreviously (?:defined|introduced|discussed|described)\b"
    r"|\bwe (?:have )?already (?:seen|learned|defined|introduced|met|discussed)\b",
    re.IGNORECASE,
)
_NON_EXPLAINING_HEADING = re.compile(
    r"\b(?:exercises?|problems?|questions?|review|summary|answers?|solutions?|quiz)\b", re.I
)

GLOSSARY_HEADWORD = "glossary_entry"
DEFINITION_SCORE = 0.85
COPULAR_DEFINITION_SCORE = 0.6
TERM_COLON_SCORE = 0.75
HEADING_EXPLANATION_SCORE = 0.5
_DEFINIENS_METHODS = frozenset({"definition_pattern", "copular_definition", "term_colon"})


@dataclass(frozen=True, slots=True)
class Classification:
    occurrence_type: OccurrenceType
    detection_method: str
    evidence_score: float


@dataclass(frozen=True, slots=True)
class SentenceCues:
    preview: bool
    back_reference: bool


def sentence_cues(block: AnnotatedBlock) -> tuple[SentenceCues, ...]:
    cues: list[SentenceCues] = []
    for number in range(len(block.sentences)):
        start, end = block.sentence_span(number)
        sentence = block.text[start:end]
        cues.append(
            SentenceCues(
                preview=bool(_PREVIEW.search(sentence)),
                back_reference=bool(BACK_REFERENCE.search(sentence)),
            )
        )
    return tuple(cues)


def _content_tokens(block: AnnotatedBlock, first: int, last: int) -> list[str]:
    words: list[str] = []
    for token in block.tokens[first:last]:
        if not any(character.isalnum() for character in token.text):
            continue
        if token.lower in _HEADING_SKIP or _HEADING_NUMBER.match(token.text):
            continue
        words.append(token.lemma)
    return words


def heading_explains(block: AnnotatedBlock, first: int, last: int) -> bool:
    """A heading explains a concept only when the heading is essentially that concept."""
    heading = _content_tokens(block, 0, len(block.tokens))
    concept = _content_tokens(block, first, last)
    return bool(concept) and heading == concept


def _copular_noun_phrase(block: AnnotatedBlock, last: int) -> bool:
    """True when the term is followed by ``is``/``are`` and a noun phrase."""
    index = last
    tokens = block.tokens
    while index < len(tokens) and not any(character.isalnum() for character in tokens[index].text):
        index += 1
    if index >= len(tokens) or tokens[index].lower not in _COPULA:
        return False
    index += 1
    saw_noun = False
    while index < len(tokens) and tokens[index].sentence == tokens[last - 1].sentence:
        token = tokens[index]
        if not any(character.isalnum() for character in token.text):
            index += 1
            continue
        if token.lower in _DETERMINERS or token.is_adjective:
            index += 1
            continue
        if token.tag == "VBG":
            # "is spending by households" is a definition; "are having surgery" is not.
            following = next(
                (
                    later
                    for later in tokens[index + 1 :]
                    if later.sentence == token.sentence
                    and any(character.isalnum() for character in later.text)
                ),
                None,
            )
            saw_noun = following is None or following.lower in {
                "by",
                "of",
                "for",
                "on",
                "in",
                "from",
                "with",
            }
            break
        saw_noun = token.is_noun
        break
    return saw_noun


def _defines_complete_term(block: AnnotatedBlock, last: int) -> bool:
    """False when the span is only a modifier of a longer term ("quantity demanded")."""
    tokens = block.tokens
    sentence = tokens[last - 1].sentence
    index = last
    while index < len(tokens) and tokens[index].sentence == sentence:
        token = tokens[index]
        if token.tag in _TERM_CONTINUATION_TAGS or token.text in {"'s", "\u2019s"}:
            return False
        if not any(character.isalnum() for character in token.text):
            index += 1
            continue
        # "we call the good an inferior good" names the longer phrase, not "good".
        if token.lower in _DETERMINERS:
            return False
        if token.lower in _COORDINATORS:
            following = next(
                (
                    later
                    for later in tokens[index + 1 :]
                    if later.sentence == sentence
                    and any(character.isalnum() for character in later.text)
                ),
                None,
            )
            return following is None or not (following.is_noun or following.is_adjective)
        return not (token.is_noun or token.is_adjective)
    return True


def _colon_defines(after: str) -> bool:
    """A colon or dash definition must introduce a short prose gloss, not a numeric label."""
    match = _TERM_COLON.match(after)
    if match is None:
        return False
    rest = after[match.end() :].lstrip()
    if not rest or not rest[0].isalpha():
        return False
    words = [word for word in rest.split() if any(character.isalpha() for character in word)]
    return len(words) >= _MIN_COLON_DEFINITION_WORDS


def _is_proper_name(block: AnnotatedBlock, first: int, last: int) -> bool:
    tokens = [
        token
        for token in block.tokens[first:last]
        if any(character.isalpha() for character in token.text)
    ]
    if not tokens or all(token.text.isupper() for token in tokens):
        return False
    return all(token.tag in _PROPER_NOUN_TAGS for token in tokens)


def definition_cue(block: AnnotatedBlock, first: int, last: int) -> Classification | None:
    """Return a DEFINITION classification if tokens [first, last) are the defined term."""
    if not _defines_complete_term(block, last):
        return None
    sentence = block.tokens[first].sentence
    sentence_start, sentence_end = block.sentence_span(sentence)
    start, end = block.tokens[first].start, block.tokens[last - 1].end
    before = block.text[sentence_start:start]
    after = block.text[end:sentence_end]
    defining_frame = bool(_SENTENCE_START.match(before))
    hypothetical = bool(_HYPOTHETICAL.search(before))
    question = block.text[sentence_start:sentence_end].rstrip().endswith("?")
    following = after.lstrip().split()
    renamed_object = bool(_WE_CALL.search(before)) and bool(
        following and following[0].lower().strip(".,;:") in _PREPOSITIONS
    )
    parenthetical = _parenthetical_acronym_cue(block, first, last)
    if parenthetical is not None:
        return parenthetical
    exemplifying = _exemplifying_relative_cue(block, first, last, before, after)
    if exemplifying is not None:
        return exemplifying
    if (
        not hypothetical
        and not question
        and not renamed_object
        and (
            _NAMED_AFTER.search(before)
            or _DEFINED_BEFORE.match(after)
            or (defining_frame and _MEANS_OR_REFERS.match(after))
            or (_BY_WE_MEAN.match(after) and _BY_FRAME.search(before))
        )
    ):
        return Classification(OccurrenceType.DEFINITION, "definition_pattern", DEFINITION_SCORE)
    at_block_start = block.block.kind in {BlockKind.LIST_ITEM, BlockKind.PARAGRAPH} and start <= 2
    if at_block_start and _colon_defines(after):
        return Classification(OccurrenceType.DEFINITION, "term_colon", TERM_COLON_SCORE)
    if (
        defining_frame
        and not question
        and not hypothetical
        and not _is_proper_name(block, first, last)
        and _copular_noun_phrase(block, last)
        and _definiens_present(after)
    ):
        return Classification(
            OccurrenceType.DEFINITION, "copular_definition", COPULAR_DEFINITION_SCORE
        )
    if (
        not question
        and not hypothetical
        and _UNFINISHED_DEFINITOR.match(after)
        and _following_gloss(block, sentence)
    ):
        return Classification(OccurrenceType.DEFINITION, "definition_pattern", DEFINITION_SCORE)
    return None


def _definiens_present(after: str) -> bool:
    words = [word for word in after.split() if any(character.isalpha() for character in word)]
    return len(words) >= 2


def _parenthetical_acronym_cue(
    block: AnnotatedBlock, first: int, last: int
) -> Classification | None:
    """Treat ``Long Form (ACRONYM)`` and in-parens first mentions as definitions."""
    from engine.analysis.concepts import (  # noqa: PLC0415
        _abbreviates,
        _acronym_expansion,
        _is_acronym,
    )

    tokens = block.tokens
    if not _defines_complete_term(block, last):
        return None
    start, end = tokens[first].start, tokens[last - 1].end
    sentence = tokens[first].sentence
    _sentence_start, sentence_end = block.sentence_span(sentence)
    after = block.text[end:sentence_end]

    paren_acronym = _PAREN_ACRONYM.match(after)
    if paren_acronym is not None:
        letters = paren_acronym.group(1).removesuffix("s").lower()
        term_words = [
            token.lower
            for token in tokens[first:last]
            if any(character.isalpha() for character in token.text)
        ]
        if term_words and _abbreviates(letters, term_words):
            return Classification(
                OccurrenceType.DEFINITION, "acronym_expansion", DEFINITION_SCORE
            )

    if (
        first > 0
        and tokens[first - 1].text == "("
        and last < len(tokens)
        and tokens[last].text == ")"
        and _is_acronym(tokens[first])
        and _acronym_expansion(block, first - 1, 8) is not None
    ):
        return Classification(
            OccurrenceType.DEFINITION, "acronym_expansion", DEFINITION_SCORE
        )

    return None


def _exemplifying_relative_cue(
    block: AnnotatedBlock, first: int, last: int, before: str, after: str
) -> Classification | None:
    """A term followed by a same-sentence ``where``/``which`` gloss is being introduced."""
    if not _EXEMPLIFYING_RELATIVE.match(after) or not _definiens_present(after):
        return None
    if not _defines_complete_term(block, last):
        return None
    if not (_SENTENCE_START.match(before) or _EXEMPLIFYING_TERM_FRAME.search(before)):
        return None
    if _HYPOTHETICAL.search(before):
        return None
    return Classification(
        OccurrenceType.DEFINITION, "exemplifying_relative", COPULAR_DEFINITION_SCORE
    )


def _following_gloss(block: AnnotatedBlock, sentence: int) -> bool:
    if sentence + 1 >= len(block.sentences):
        return False
    start, end = block.sentence_span(sentence + 1)
    gloss = block.text[start:end].strip()
    if not gloss or gloss.endswith("?"):
        return False
    words = [word for word in gloss.split() if any(character.isalpha() for character in word)]
    return len(words) >= 3


def classify(
    block: AnnotatedBlock,
    first: int,
    last: int,
    cues: tuple[SentenceCues, ...],
    section_kind: SectionKind,
) -> Classification:
    kind = block.block.kind
    if kind == BlockKind.INDEX_ENTRY:
        return Classification(OccurrenceType.INDEX, "index_locator", 0.4)
    if kind == BlockKind.GLOSSARY_ENTRY or section_kind == SectionKind.GLOSSARY:
        # Only the headword is glossed; other terms are part of the gloss text.
        if block.tokens[first].start <= 3:
            return Classification(OccurrenceType.GLOSSARY, GLOSSARY_HEADWORD, 0.9)
        return Classification(OccurrenceType.GLOSSARY, "glossary_text", 1.0)
    if kind == BlockKind.HEADING:
        if _NON_EXPLAINING_HEADING.search(block.text) or not heading_explains(block, first, last):
            return Classification(OccurrenceType.MENTION, "heading", 1.0)
        return Classification(
            OccurrenceType.EXPLANATION, "section_heading", HEADING_EXPLANATION_SCORE
        )
    sentence = cues[block.tokens[first].sentence] if cues else SentenceCues(False, False)
    if sentence.preview:
        return Classification(OccurrenceType.PREVIEW, "preview_cue", 0.7)
    if section_kind == SectionKind.FRONT_MATTER:
        return Classification(OccurrenceType.PREVIEW, "front_matter", 0.5)
    if kind not in {BlockKind.EXERCISE}:
        definition = definition_cue(block, first, last)
        if definition is not None:
            return definition
    if sentence.back_reference:
        return Classification(OccurrenceType.CROSS_REFERENCE, "back_reference_cue", 0.7)
    if kind == BlockKind.EXERCISE:
        return Classification(OccurrenceType.EXERCISE, "exercise_block", 1.0)
    if kind == BlockKind.EXAMPLE:
        return Classification(OccurrenceType.EXAMPLE, "example_block", 1.0)
    return Classification(OccurrenceType.MENTION, "mention", 1.0)


def promote_cross_sentence_definitions(
    blocks: tuple[AnnotatedBlock, ...] | list[AnnotatedBlock],
    occurrences: list[Occurrence],
) -> list[Occurrence]:
    """Use the next sentence as the gloss when a definitor is left unfinished."""
    by_block: dict[int, list[int]] = {}
    for index, occurrence in enumerate(occurrences):
        by_block.setdefault(occurrence.block_position, []).append(index)
    promoted = list(occurrences)
    ordered = list(blocks)
    for position, block in enumerate(ordered):
        for sentence in range(len(block.sentences)):
            start, end = block.sentence_span(sentence)
            sentence_text = block.text[start:end]
            if not re.search(
                r"\b(?:is|are)\s+defined\s+as\s+follows\b[:.]?\s*$", sentence_text, re.I
            ):
                continue
            gloss_ok = _following_gloss(block, sentence)
            if not gloss_ok and position + 1 < len(ordered):
                follower = ordered[position + 1]
                if follower.block.section_index == block.block.section_index and follower.sentences:
                    gloss_start, gloss_end = follower.sentence_span(0)
                    gloss = follower.text[gloss_start:gloss_end].strip()
                    words = [
                        word
                        for word in gloss.split()
                        if any(character.isalpha() for character in word)
                    ]
                    gloss_ok = bool(gloss) and not gloss.endswith("?") and len(words) >= 3
            if not gloss_ok:
                continue
            for occ_index in by_block.get(block.block.position, []):
                occurrence = promoted[occ_index]
                if not (start <= occurrence.start < end):
                    continue
                after = block.text[occurrence.end : end]
                if not re.search(
                    r"^\s*(?:is|are)\s+defined\s+as\s+follows\b[:.]?\s*$", after, re.I
                ):
                    continue
                if occurrence.occurrence_type in {
                    OccurrenceType.DEFINITION,
                    OccurrenceType.GLOSSARY,
                    OccurrenceType.INDEX,
                }:
                    continue
                promoted[occ_index] = replace(
                    occurrence,
                    occurrence_type=OccurrenceType.DEFINITION,
                    detection_method="definition_pattern",
                    evidence_score=DEFINITION_SCORE,
                )
    return promoted


def _sentence_for_char(block: AnnotatedBlock, char_offset: int) -> int:
    for token in block.tokens:
        if token.end > char_offset:
            return token.sentence
    return block.tokens[-1].sentence if block.tokens else 0


def concepts_introduced_in_definiens(
    blocks: tuple[AnnotatedBlock, ...] | list[AnnotatedBlock],
    occurrences: Sequence[Occurrence],
) -> frozenset[int]:
    """Concept indices that appear inside another concept's defining sentence complement."""
    blocks_by_pos = {block.block.position: block for block in blocks}
    by_block: dict[int, list[Occurrence]] = defaultdict(list)
    for occurrence in occurrences:
        by_block[occurrence.block_position].append(occurrence)

    introduced: set[int] = set()
    for block_pos, block_occurrences in by_block.items():
        block = blocks_by_pos.get(block_pos)
        if block is None:
            continue
        definitions = [
            occurrence
            for occurrence in block_occurrences
            if occurrence.occurrence_type == OccurrenceType.DEFINITION
            and occurrence.detection_method in _DEFINIENS_METHODS
        ]
        for definition in definitions:
            sentence = _sentence_for_char(block, definition.start)
            _sentence_start, sentence_end = block.sentence_span(sentence)
            definiens_start = definition.end
            if definiens_start >= sentence_end:
                continue
            for other in block_occurrences:
                if other.concept == definition.concept:
                    continue
                if other.occurrence_type not in {
                    OccurrenceType.MENTION,
                    OccurrenceType.EXAMPLE,
                    OccurrenceType.EXERCISE,
                }:
                    continue
                if other.start < definiens_start or other.end > sentence_end:
                    continue
                introduced.add(other.concept)
    return frozenset(introduced)


def demote_undeveloped_headings(
    annotated_blocks: tuple[AnnotatedBlock, ...] | list[AnnotatedBlock],
    occurrences: list[Occurrence],
) -> list[Occurrence]:
    """A heading explains a concept only when the section body also uses that concept."""
    body_uses: dict[tuple[int, int], bool] = {}
    blocks = {block.block.position: block for block in annotated_blocks}
    for occurrence in occurrences:
        block = blocks.get(occurrence.block_position)
        if block is None or block.block.kind == BlockKind.HEADING:
            continue
        if occurrence.occurrence_type in {OccurrenceType.GLOSSARY, OccurrenceType.INDEX}:
            continue
        body_uses[(occurrence.section_index, occurrence.concept)] = True
    refined: list[Occurrence] = []
    for occurrence in occurrences:
        if occurrence.detection_method == "section_heading" and not body_uses.get(
            (occurrence.section_index, occurrence.concept)
        ):
            refined.append(
                replace(
                    occurrence,
                    occurrence_type=OccurrenceType.MENTION,
                    detection_method="heading",
                    evidence_score=1.0,
                )
            )
        else:
            refined.append(occurrence)
    return refined

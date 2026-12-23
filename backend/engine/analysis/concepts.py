"""Concept extraction: terminological noun phrases (Agrawal et al. 2012, after Justeson & Katz).

Candidates are maximal ``A*N+`` token sequences (adjectives followed by nouns) found with spaCy
part-of-speech tags, plus terms signalled by structure: glossary entries, section headings, and
definition patterns. Candidates are filtered for commonness with wordfreq (a local stand-in for
the Microsoft Web N-gram probabilities used in the paper), a curated boilerplate list, and a
minimum frequency, then ranked by TF-IDF distinctiveness across sections.

Concept keys are lowercase with the head noun lemmatized ("Eigenvalues" -> "eigenvalue",
"linear combinations" -> "linear combination"); modifiers keep their surface form so that
"sales tax" does not become "sale tax".
"""

import functools
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from importlib import resources
from typing import Any

from engine.analysis.annotation import (
    PROPER_NOUN_TAGS,
    AnnotatedBlock,
    AnnotatedDocument,
    Token,
    annotate_texts,
    normalize_lemma,
)
from engine.analysis.configuration import AnalysisConfiguration
from engine.analysis.explanations import definition_cue
from engine.ingestion.schemas import BlockKind, SectionKind

STRONG_SOURCES = frozenset({"glossary", "definition", "acronym", "index"})
_ACRONYM_CONNECTORS = frozenset({"of", "and", "for", "in", "on", "to", "the"})

_HYPHEN_TAG = "HYPH"
_ACRONYM = re.compile(r"^[A-Z][A-Z0-9]{1,7}s?$")
_GLOSSARY_SEPARATOR = re.compile(r"\s*(?::|\s[-\u2013\u2014]\s)")
_PUNCTUATED_TOKEN = re.compile(r"[()/]|https?://", re.I)
_DEFINING_SOURCES = frozenset({"glossary", "definition"})


@dataclass(frozen=True, slots=True)
class ConceptEntry:
    """A concept in the analysis vocabulary, before occurrence tracking."""

    key: str
    canonical_name: str
    # Word sequences that denote the concept (its own key plus aliases and acronyms).
    match_keys: tuple[tuple[str, ...], ...]
    aliases: tuple[str, ...]
    sources: frozenset[str]
    diagnostic: bool = True
    statistics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class _Candidate:
    words: tuple[str, ...]
    count: int = 0
    surfaces: Counter[str] = field(default_factory=Counter)
    sections: Counter[int] = field(default_factory=Counter)
    sources: set[str] = field(default_factory=set)
    alias_words: set[tuple[str, ...]] = field(default_factory=set)

    @property
    def key(self) -> str:
        return join_words(self.words)


def join_words(words: Sequence[str]) -> str:
    return " ".join(words).replace(" - ", "-")


def term_words(tokens: Sequence[Token]) -> tuple[str, ...]:
    """Normalized word sequence of a term: lowercase modifiers, lemmatized head."""
    if not tokens:
        return ()
    return (*(token.lower for token in tokens[:-1]), tokens[-1].lemma)


def term_keys(terms: Sequence[str], nlp: Any = None) -> set[str]:
    """Normalize user-supplied terms (assumed knowledge, exclusions) like concept keys."""
    # Lowercase first: title-cased input ("Linear Maps") is otherwise tagged as a proper
    # noun and its head is not lemmatized.
    cleaned = [term.strip().lower() for term in terms if term.strip()]
    if not cleaned:
        return set()
    keys: set[str] = set()
    for doc in annotate_texts(cleaned, nlp=nlp):
        words = [
            token for token in doc if not (token.is_punct or token.is_space or token.pos_ == "DET")
        ]
        if words:
            head = normalize_lemma(words[-1].lower_, words[-1].lemma_.lower())
            keys.add(join_words([t.lower_ for t in words[:-1]] + [head]))
    return keys


def _resource_lines(name: str) -> list[str]:
    text = resources.files("engine.resources").joinpath(name).read_text(encoding="utf-8")
    lines = (raw.strip().lower() for raw in text.splitlines())
    return [line for line in lines if line and not line.startswith("#")]


@functools.cache
def _generic_modifiers() -> frozenset[str]:
    return frozenset(_resource_lines("generic_modifiers.txt"))


@functools.cache
def _spurious_term_heads() -> frozenset[str]:
    return frozenset(_resource_lines("spurious_term_heads.txt"))


@functools.cache
def _familiar_chart_phrases() -> frozenset[str]:
    return frozenset(_resource_lines("familiar_chart_phrases.txt"))


@functools.cache
def _boilerplate() -> tuple[frozenset[str], frozenset[str]]:
    exact: set[str] = set()
    heads: set[str] = set()
    for line in _resource_lines("boilerplate_terms.txt"):
        if line.startswith("*"):
            heads.add(line[1:])
            exact.add(line[1:])
        else:
            exact.add(line)
    return frozenset(exact), frozenset(heads)


@functools.cache
def _zipf(word: str) -> float:
    from wordfreq import zipf_frequency  # noqa: PLC0415 - loads frequency tables lazily

    return float(zipf_frequency(word, "en"))


def rarest_word_zipf(key: str) -> float:
    """General-English commonness (wordfreq Zipf) of a concept's least common word.

    A term is only as familiar as its rarest part: "membrane potential" is technical even
    though "potential" alone is common. Generic discourse modifiers ("motivating") carry no
    technical content and are ignored.
    """
    words = _content_words(key)
    return min(_zipf(word) for word in words)


def _content_words(key: str) -> list[str]:
    words = key.replace("-", " ").split()
    content = [word for word in words if word not in _generic_modifiers()]
    return content or words


def _compound_familiarity_zipf(word: str) -> float:
    """Zipf for closed compounds via spaced/hyphenated lookups and common-word splits."""
    best = _zipf(word)
    spaced = word.replace("-", " ")
    if spaced != word:
        best = max(best, _zipf(spaced))
    if "-" in word or " " in word:
        return best
    for index in range(3, len(word) - 2):
        left, right = word[:index], word[index:]
        if _zipf(left) >= 4.0 and _zipf(right) >= 4.0:
            best = max(best, _zipf(f"{left} {right}"))
    return best


def is_familiar_general_english(key: str, config: AnalysisConfiguration) -> bool:
    """Whether a normalized concept key is well-understood general vocabulary (KDD §3.2 style).

    Closed compounds such as "tradeoff" borrow familiarity from their parts ("trade off").
    Balanced multi-word phrases such as "horizontal axis" use ordinary chart language rather
    than a rare technical head noun.
    """
    normalized = join_words(key.lower().split())
    if normalized in _familiar_chart_phrases():
        return True
    words = _content_words(key)
    if not words:
        return True
    if len(words) == 1:
        return _compound_familiarity_zipf(words[0]) >= config.familiar_term_zipf
    zipfs = [_zipf(word) for word in words]
    if min(zipfs) >= config.familiar_phrase_part_zipf and (
        max(zipfs) - min(zipfs)
    ) <= config.familiar_phrase_balance_max:
        return True
    return rarest_word_zipf(key) >= config.familiar_term_zipf


def _is_term_token(token: Token) -> bool:
    if not (token.is_noun or token.is_adjective):
        return False
    if _PUNCTUATED_TOKEN.search(token.text):
        # Keep abbreviations such as "U.S." and hyphenated compounds; drop "(AD)" and URLs.
        return False
    if _ACRONYM.match(token.text):
        return True
    return (
        len(token.text) > 1
        and any(ch.isalpha() for ch in token.text)
        and not any(ch.isdigit() for ch in token.text)
    )


def _is_acronym(token: Token) -> bool:
    return bool(_ACRONYM.match(token.text)) and token.text.upper() == token.text


def is_name_span(tokens: Sequence[Token]) -> bool:
    """A span made only of proper nouns (a person or place), other than a lone acronym."""
    words = [t for t in tokens if t.tag != _HYPHEN_TAG]
    return (
        bool(words)
        and all(t.tag in PROPER_NOUN_TAGS for t in words)
        and not (len(words) == 1 and _is_acronym(words[0]))
    )


def candidate_spans(
    block: AnnotatedBlock, max_words: int, *, allow_names: bool = False
) -> Iterator[tuple[int, int]]:
    """Yield token ranges matching ``A*N+`` (hyphenated compounds allowed).

    Spans made only of proper nouns are skipped unless ``allow_names`` is set; title-case
    headings are tagged as proper nouns, so names are always allowed there.
    """
    tokens = block.tokens
    allow_names = allow_names or block.block.kind == BlockKind.HEADING
    count = len(tokens)
    index = 0
    while index < count:
        if not _is_term_token(tokens[index]):
            index += 1
            continue
        end = index
        while end < count and (
            _is_term_token(tokens[end])
            or (
                tokens[end].tag == _HYPHEN_TAG
                and end + 1 < count
                and end > index
                and _is_term_token(tokens[end + 1])
                and tokens[end].start == tokens[end - 1].end
            )
        ):
            end += 1
        yield from _pattern_segments(tokens, index, end, max_words, allow_names)
        index = end


def _pattern_segments(
    tokens: Sequence[Token], start: int, end: int, max_words: int, allow_names: bool
) -> Iterator[tuple[int, int]]:
    segment_start = start
    last_noun: int | None = None
    for position in range(start, end):
        token = tokens[position]
        if token.tag == _HYPHEN_TAG:
            continue
        if token.is_adjective:
            if last_noun is not None:
                yield from _clean_segment(
                    tokens, segment_start, last_noun + 1, max_words, allow_names
                )
                segment_start, last_noun = position, None
        else:
            last_noun = position
    if last_noun is not None:
        yield from _clean_segment(tokens, segment_start, last_noun + 1, max_words, allow_names)


def _clean_segment(
    tokens: Sequence[Token], start: int, end: int, max_words: int, allow_names: bool
) -> Iterator[tuple[int, int]]:
    while start < end and (
        tokens[start].tag == _HYPHEN_TAG
        or tokens[start].lower in _generic_modifiers()
        or (tokens[start].is_stop and not _is_acronym(tokens[start]))
    ):
        start += 1
    words = [p for p in range(start, end) if tokens[p].tag != _HYPHEN_TAG]
    if not words:
        return
    if len(words) > max_words:
        start = words[-max_words]
    if not allow_names and is_name_span(tokens[start:end]):
        # Names of people and places are not subject concepts (acronyms are kept).
        return
    yield start, end


_GLOSSARY_CONNECTORS = frozenset({"of", "and", "for", "in", "on"})
_DEFINITION_START = frozenset(
    {"a", "an", "the", "see", "when", "where", "if", "that", "which", "who", "whom"}
)


def _next_word(tokens: Sequence[Token], index: int) -> Token | None:
    return next(
        (
            later
            for later in tokens[index + 1 :]
            if any(character.isalnum() for character in later.text)
        ),
        None,
    )


_RELATIVE_START = frozenset({"that", "which", "who", "whom"})


def _definition_starts_at(tokens: Sequence[Token], index: int, *, previous_noun: bool) -> bool:
    if index >= len(tokens):
        return True
    token = tokens[index]
    following = _next_word(tokens, index)
    if token.lower in _DEFINITION_START:
        return True
    if token.tag.startswith("VB"):
        # "curve a graphic" is still the headword; "being equal" starts the definition.
        return following is None or following.lower not in {"a", "an", "the"}
    if following is None:
        return False
    # "complements goods that ...": a second noun begins the gloss, not the headword.
    if (
        previous_noun
        and token.is_noun
        and (
            following.lower in _RELATIVE_START
            or following.tag.startswith("VB")
            or following.is_noun
        )
    ):
        return True
    after = _next_word(tokens, next(i for i, item in enumerate(tokens) if item is following))
    # "other things being equal": the definition begins at the adjective.
    return (
        after is not None
        and (following.is_noun or following.is_adjective)
        and (after.lower in _DEFINITION_START or after.tag.startswith("VB"))
    )


def _uncoloned_glossary_term(block: AnnotatedBlock, max_words: int) -> tuple[int, int] | None:
    """Headword of a glossary line with no colon: ``demand curve a graphic ...``."""
    tokens = block.tokens
    end = 0
    content = 0
    seen_noun = False
    previous_noun: str | None = None
    previous_was_noun = False
    while end < len(tokens) and content < max_words:
        token = tokens[end]
        if token.tag == _HYPHEN_TAG or token.text == "-":
            end += 1
            continue
        if not any(character.isalnum() for character in token.text):
            break
        if seen_noun and _definition_starts_at(tokens, end, previous_noun=previous_was_noun):
            break
        if token.is_noun or token.is_adjective or _is_acronym(token) or token.tag == "CD":
            if token.is_noun and token.lemma == previous_noun:
                break
            following = _next_word(tokens, end)
            # "inferior good a good": the tagger often marks the head noun as an adjective.
            if (
                token.is_noun
                or _is_acronym(token)
                or (
                    token.is_adjective
                    and following is not None
                    and (
                        following.lower in _DEFINITION_START
                        or following.tag.startswith(("VB", "RB"))
                    )
                )
            ):
                seen_noun = True
                previous_noun = token.lemma
                previous_was_noun = True
            else:
                previous_was_noun = False
            end += 1
            content += 1
            continue
        following = _next_word(tokens, end)
        if token.tag.startswith("VB") and (
            not seen_noun or (following is not None and following.lower in _DEFINITION_START)
        ):
            # Taggers often read glossary heads as verbs: "supply the ...", "curve a ...".
            seen_noun = True
            previous_noun = token.lemma
            previous_was_noun = True
            end += 1
            content += 1
            continue
        if (seen_noun or content > 0) and token.lower in _GLOSSARY_CONNECTORS:
            end += 1
            content += 1
            previous_was_noun = False
            continue
        break
    while end > 0 and (
        tokens[end - 1].lower in _GLOSSARY_CONNECTORS or tokens[end - 1].tag == _HYPHEN_TAG
    ):
        end -= 1
    if end == 0 or not seen_noun:
        return None
    return 0, end


def glossary_headword_span(block: AnnotatedBlock, max_words: int) -> tuple[int, int] | None:
    return _glossary_term(block, max_words)


def _index_term(block: AnnotatedBlock, max_words: int) -> tuple[int, int] | None:
    parsed = str(block.block.locator.get("index_term") or "").strip()
    if parsed:
        wanted = [part.lower() for part in parsed.replace("-", " ").split() if part]
        words = [
            index
            for index, token in enumerate(block.tokens)
            if any(character.isalnum() for character in token.text)
        ]
        if wanted and len(words) >= len(wanted):
            head = words[: len(wanted)]
            surface = [block.tokens[index].lower for index in head]
            if surface == wanted or len(wanted) <= max_words:
                return head[0], head[-1] + 1
    return _glossary_term(block, max_words)


def _leading_bold_headword(block: AnnotatedBlock, max_words: int) -> tuple[int, int] | None:
    """Use a leading bold run as the glossary headword when the publisher marked it."""
    spans = block.block.style.get("emphasis")
    if not isinstance(spans, list | tuple):
        return None
    end_char = 0
    for span in spans:
        if not isinstance(span, dict) or not span.get("bold"):
            continue
        start = int(span.get("start", 0))
        end = int(span.get("end", 0))
        if start > end_char + 1:
            break
        if start <= 1 or start <= end_char + 1:
            end_char = max(end_char, end)
    if end_char <= 0:
        return None
    indexes = [
        index
        for index, token in enumerate(block.tokens)
        if token.start < end_char and token.end > 0 and any(ch.isalnum() for ch in token.text)
    ]
    if not indexes or indexes[0] != 0 or len(indexes) > max_words:
        return None
    return 0, indexes[-1] + 1


def _glossary_term(block: AnnotatedBlock, max_words: int) -> tuple[int, int] | None:
    bold = _leading_bold_headword(block, max_words)
    if bold is not None:
        return bold
    separator = _GLOSSARY_SEPARATOR.search(block.text)
    limit = separator.start() if separator and separator.start() <= 80 else None
    if limit is None:
        uncoloned = _uncoloned_glossary_term(block, max_words)
        if uncoloned is not None:
            return uncoloned
    for first, last in candidate_spans(block, max_words, allow_names=True):
        if block.tokens[first].start > 3:
            break
        if limit is None or block.tokens[last - 1].end <= limit:
            return first, last
    # Headwords such as "Good:" are often tagged as adjectives, so A*N+ finds no noun.
    if limit is None:
        return None
    indexes = [
        index
        for index, token in enumerate(block.tokens)
        if token.end <= limit and _is_term_token(token)
    ]
    if indexes and indexes[0] == 0 and len(indexes) <= max_words:
        return indexes[0], indexes[-1] + 1
    return None


def _abbreviates(letters: str, words: Sequence[str]) -> bool:
    """Whether ``letters`` read off ``words`` in order, taking a non-empty prefix of every
    content word and optionally of connectors: "principal component analysis" -> PCA,
    "analysis of variance" -> ANOVA."""

    def match(letter: int, word: int) -> bool:
        if word == len(words):
            return letter == len(letters)
        text = words[word]
        if text in _ACRONYM_CONNECTORS and match(letter, word + 1):
            return True
        take = 1
        while take <= len(text) and text[:take] == letters[letter : letter + take]:
            if match(letter + take, word + 1):
                return True
            take += 1
        return False

    return bool(letters) and match(0, 0)


def _acronym_expansion(block: AnnotatedBlock, end: int, max_words: int) -> tuple[int, str] | None:
    """Detect "expansion (ACRONYM)" where the expansion ends at token ``end``.

    Returns the start token of the shortest expansion the acronym abbreviates, and the
    acronym's normalized form.
    """
    tokens = block.tokens
    if end + 2 >= len(tokens) or tokens[end].text != "(" or tokens[end + 2].text != ")":
        return None
    acronym = tokens[end + 1]
    if not _is_acronym(acronym):
        return None
    letters = acronym.text.removesuffix("s").lower()
    words: list[str] = []
    start = end
    while start > 0 and len(words) < max_words + 2:
        token = tokens[start - 1]
        if token.tag != _HYPHEN_TAG:
            if not (_is_term_token(token) or token.lower in _ACRONYM_CONNECTORS):
                break
            words.insert(0, token.lower)
        start -= 1
        if words and words[0] not in _ACRONYM_CONNECTORS and _abbreviates(letters, words):
            return start, acronym.lemma
    return None


class _Collector:
    def __init__(self, config: AnalysisConfiguration) -> None:
        self.config = config
        self.candidates: dict[tuple[str, ...], _Candidate] = {}
        self.acronyms: dict[tuple[str, ...], set[str]] = defaultdict(set)

    def add(
        self, block: AnnotatedBlock, first: int, last: int, source: str | None = None
    ) -> _Candidate:
        tokens = block.tokens[first:last]
        words = term_words(tokens)
        candidate = self.candidates.get(words)
        if candidate is None:
            candidate = self.candidates[words] = _Candidate(words=words)
        candidate.count += 1
        candidate.surfaces[block.text[tokens[0].start : tokens[-1].end]] += 1
        candidate.sections[block.block.section_index] += 1
        if source:
            candidate.sources.add(source)
        return candidate

    def collect(self, block: AnnotatedBlock, section_kind: SectionKind) -> None:
        max_words = self.config.max_concept_words
        kind = block.block.kind
        if kind == BlockKind.GLOSSARY_ENTRY or section_kind == SectionKind.GLOSSARY:
            span = _glossary_term(block, max_words)
            if span is not None:
                self.add(block, *span, source="glossary")
            return
        if kind == BlockKind.INDEX_ENTRY:
            span = _index_term(block, max_words)
            if span is not None:
                self.add(block, *span, source="index")
            return
        self._collect_emphasis(block, max_words)
        chunk_ends = {end for _, end in block.noun_chunks}
        for first, last in candidate_spans(block, max_words, allow_names=True):
            source = None
            if kind == BlockKind.HEADING:
                if (
                    is_name_span(block.tokens[first:last])
                    and rarest_word_zipf(join_words(term_words(block.tokens[first:last])))
                    >= self.config.familiar_term_zipf
                ):
                    # Section titles name places and institutions ("The United States ...");
                    # they are not terminology unless the book defines them elsewhere.
                    continue
                source = "heading"
            elif definition_cue(block, first, last) is not None:
                source = "definition"
            elif is_name_span(block.tokens[first:last]):
                # Eponymous terms ("the Lagrangian") count only once explicitly defined.
                continue
            candidate = self.add(block, first, last, source=source)
            if last in chunk_ends:
                candidate.sources.add("noun_chunk")
            else:
                candidate.sources.add("pattern")
            expansion = _acronym_expansion(block, last, max_words)
            if expansion is not None:
                start, acronym = expansion
                if start != first:
                    # The expansion is longer than the A*N+ span ("analysis of variance").
                    candidate = self.add(block, start, last)
                candidate.sources.add("acronym")
                self.acronyms[candidate.words].add(acronym)

    def _collect_emphasis(self, block: AnnotatedBlock, max_words: int) -> None:
        """Emphasis marks a candidate. It is not a definition and not a verdict of termhood."""
        spans = block.block.style.get("emphasis")
        if not isinstance(spans, list | tuple):
            return
        for span in spans:
            if not isinstance(span, dict):
                continue
            start = int(span.get("start", 0))
            end = int(span.get("end", 0))
            indexes = [
                index
                for index, token in enumerate(block.tokens)
                if token.end > start and token.start < end and _is_term_token(token)
            ]
            if not indexes or len(indexes) > max_words:
                continue
            first, last = indexes[0], indexes[-1] + 1
            if last - first == 0 or is_name_span(block.tokens[first:last]):
                continue
            self.add(block, first, last, source="emphasis")


def _is_rare_variant(
    candidate: _Candidate, config: AnalysisConfiguration, established: set[tuple[str, ...]]
) -> bool:
    """A once-used term that only adds modifiers to an established one is a variant of it
    ("highest electronegativity"), not new terminology, and must not take its mentions."""
    if candidate.count >= config.minimum_concept_frequency or candidate.sources & STRONG_SOURCES:
        return False
    words = candidate.words
    return any(words[start:] in established for start in range(1, len(words)))


def _rejected(candidate: _Candidate, config: AnalysisConfiguration, excluded: set[str]) -> bool:
    key = candidate.key
    words = [word for word in candidate.words if word != "-"]
    if key in excluded or len(key) < 3 or any(len(word) < 2 for word in words):
        return True
    if _PUNCTUATED_TOKEN.search(key):
        return True
    exact, heads = _boilerplate()
    if key in exact or words[-1] in heads:
        return True
    everyday_unigram = len(words) == 1 and _zipf(words[0]) >= config.common_word_zipf
    # A heading is not enough to admit a single everyday word ("people", "right").
    # Glossary entries and true definitions still keep economics unigrams such as "good".
    if everyday_unigram and not (candidate.sources & _DEFINING_SOURCES):
        return True
    strong = bool(candidate.sources & STRONG_SOURCES)
    if strong:
        return False
    if candidate.count < config.minimum_concept_frequency:
        return rarest_word_zipf(key) >= config.rare_term_zipf
    if words[-1] in _spurious_term_heads():
        return True
    if len(words) == 1:
        return _zipf(words[0]) >= config.common_word_zipf
    if len(words) >= 3:
        return rarest_word_zipf(key) >= config.rare_term_zipf
    return all(_zipf(word) >= config.common_phrase_word_zipf for word in words)


def _tfidf_by_key(candidates: Sequence[_Candidate]) -> dict[str, float]:
    """Maximum TF-IDF of each candidate over sections (sections are the documents)."""
    sections = sorted({section for c in candidates for section in c.sections})
    if len(sections) < 2:
        return {candidate.key: 1.0 for candidate in candidates}
    from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: PLC0415 - heavy import

    documents = [
        [c.key for c in candidates for _ in range(c.sections.get(section, 0))]
        for section in sections
    ]
    vectorizer = TfidfVectorizer(analyzer=lambda keys: keys, lowercase=False)
    matrix = vectorizer.fit_transform(documents)
    maxima = matrix.max(axis=0).toarray().ravel()
    return {key: float(maxima[i]) for i, key in enumerate(vectorizer.get_feature_names_out())}


def _merge_variants(candidates: list[_Candidate]) -> list[_Candidate]:
    """Merge spelling variants: "eigen-value", "eigen value", "eigenvalue"."""
    groups: dict[str, list[_Candidate]] = defaultdict(list)
    for candidate in candidates:
        groups[candidate.key.replace("-", "").replace(" ", "")].append(candidate)
    merged: list[_Candidate] = []
    for group in groups.values():
        group.sort(key=lambda c: (-c.count, c.key))
        primary = group[0]
        for other in group[1:]:
            primary.count += other.count
            primary.surfaces.update(other.surfaces)
            primary.sections.update(other.sections)
            primary.sources |= other.sources
            primary.alias_words.add(other.words)
            primary.alias_words |= other.alias_words
        merged.append(primary)
    return merged


_UNFINISHED_DEFINITOR = re.compile(
    r"\b(?:is|are)\s+defined\s+as\s+follows\b[:.]?\s*$",
    re.IGNORECASE,
)


def _mark_cross_sentence_definitions(collector: _Collector, annotated: AnnotatedDocument) -> None:
    blocks = annotated.blocks
    for position, block in enumerate(blocks):
        for sentence in range(len(block.sentences)):
            start, end = block.sentence_span(sentence)
            if _UNFINISHED_DEFINITOR.search(block.text[start:end]) is None:
                continue
            gloss = ""
            if sentence + 1 < len(block.sentences):
                gloss_start, gloss_end = block.sentence_span(sentence + 1)
                gloss = block.text[gloss_start:gloss_end]
            elif (
                position + 1 < len(blocks)
                and blocks[position + 1].block.section_index == block.block.section_index
                and blocks[position + 1].sentences
            ):
                gloss_start, gloss_end = blocks[position + 1].sentence_span(0)
                gloss = blocks[position + 1].text[gloss_start:gloss_end]
            words = [
                word for word in gloss.split() if any(character.isalpha() for character in word)
            ]
            if len(words) < 3 or gloss.strip().endswith("?"):
                continue
            for first, last in candidate_spans(block, collector.config.max_concept_words):
                if block.tokens[first].sentence != sentence:
                    continue
                after = block.text[block.tokens[last - 1].end : end]
                if _UNFINISHED_DEFINITOR.search(after):
                    collector.add(block, first, last, source="definition")


def extract_concepts(
    annotated: AnnotatedDocument,
    config: AnalysisConfiguration,
    *,
    excluded_keys: set[str] | None = None,
    assumed_keys: set[str] | None = None,
) -> list[ConceptEntry]:
    collector = _Collector(config)
    section_kinds = {section.index: section.kind for section in annotated.document.sections}
    for block in annotated.blocks:
        collector.collect(block, section_kinds.get(block.block.section_index, SectionKind.SECTION))
    _mark_cross_sentence_definitions(collector, annotated)

    excluded = excluded_keys or set()
    assumed = assumed_keys or set()
    candidates = list(collector.candidates.values())
    # Acronyms are aliases of their expansion rather than concepts of their own.
    acronym_owner: dict[str, tuple[str, ...]] = {}
    for words, acronyms in collector.acronyms.items():
        for acronym in acronyms:
            acronym_owner.setdefault(acronym, words)
            collector.candidates[words].alias_words.add((acronym,))
    for candidate in candidates:
        if len(candidate.words) == 1 and candidate.words[0] in acronym_owner:
            owner = collector.candidates[acronym_owner[candidate.words[0]]]
            if owner is not candidate:
                owner.count += candidate.count
                owner.sections.update(candidate.sections)
                candidate.count = 0
    candidates = _merge_variants([c for c in candidates if c.count > 0])

    established = {
        c.words
        for c in candidates
        if c.count >= config.minimum_concept_frequency or c.sources & STRONG_SOURCES
    }
    kept = [
        c
        for c in candidates
        if c.key in assumed
        or not (_rejected(c, config, excluded) or _is_rare_variant(c, config, established))
    ]
    tfidf = _tfidf_by_key(kept)
    kept.sort(
        key=lambda c: (
            not (c.sources & STRONG_SOURCES or c.key in assumed),
            -tfidf.get(c.key, 0.0) * math.log1p(c.count),
            c.key,
        )
    )
    kept = kept[: config.max_concepts]

    from engine.analysis.termhood import measure_termhood  # noqa: PLC0415 - avoids a cycle

    termhood = measure_termhood(
        annotated,
        [(candidate.words, frozenset(candidate.sources)) for candidate in kept],
        config,
    )

    entries: list[ConceptEntry] = []
    for candidate in sorted(kept, key=lambda c: c.key):
        alias_words = sorted(candidate.alias_words - {candidate.words})
        surface = max(candidate.surfaces.items(), key=lambda item: (item[1], -len(item[0])))[0]
        # Keep author casing only where it is meaningful ("Fourier transform", "DNA").
        keeps_case = any(character.isupper() for character in surface[1:])
        scored = termhood.get(candidate.key)
        entries.append(
            ConceptEntry(
                key=candidate.key,
                canonical_name=surface if keeps_case else candidate.key,
                match_keys=(candidate.words, *alias_words),
                aliases=tuple(join_words(words) for words in alias_words)[:20],
                sources=frozenset(candidate.sources),
                diagnostic=True if scored is None else scored.diagnostic,
                statistics={
                    "candidate_count": candidate.count,
                    "tfidf": round(tfidf.get(candidate.key, 0.0), 6),
                    "zipf": round(_zipf(candidate.words[-1]), 2),
                    "diagnostic": True if scored is None else scored.diagnostic,
                    "c_value": 0.0 if scored is None else scored.c_value,
                    "term_frequency": candidate.count if scored is None else scored.frequency,
                    "teaching_sections": 0 if scored is None else scored.teaching_sections,
                    "example_only": False if scored is None else scored.example_only,
                    "author_signal": bool(candidate.sources & {"glossary", "definition"}),
                    "index_signal": "index" in candidate.sources,
                },
            )
        )
    return entries

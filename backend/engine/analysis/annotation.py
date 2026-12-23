"""Linguistic annotation: spaCy runs exactly once per analysis.

The spaCy ``Doc`` objects are converted into small immutable records so that later stages are
plain Python, deterministic, and testable without the model. The model is loaded lazily from
the installed ``en_core_web_sm`` package and is never downloaded at runtime.
"""

import dataclasses
import functools
import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib import metadata
from typing import Any

from engine.ingestion.schemas import SUBSTANTIVE_BLOCK_KINDS, Block, BlockKind, IngestedDocument

logger = logging.getLogger(__name__)

MODEL_NAME = "en_core_web_sm"
# Named-entity recognition is not used and is the slowest pipe; excluding it halves runtime.
_EXCLUDED_PIPES = ("ner",)
ANALYZED_BLOCK_KINDS = SUBSTANTIVE_BLOCK_KINDS | {BlockKind.HEADING, BlockKind.INDEX_ENTRY}

ADJECTIVE_TAGS = frozenset({"JJ", "JJR", "JJS"})
NOUN_TAGS = frozenset({"NN", "NNS", "NNP", "NNPS"})
PROPER_NOUN_TAGS = frozenset({"NNP", "NNPS"})


class ModelNotInstalledError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Token:
    text: str
    lower: str
    lemma: str
    tag: str
    dep: str
    head: int
    start: int
    end: int
    sentence: int
    # Global position among word tokens (punctuation shares the preceding word's index).
    word_index: int
    is_stop: bool
    is_alpha: bool

    @property
    def is_noun(self) -> bool:
        return self.tag in NOUN_TAGS

    @property
    def is_adjective(self) -> bool:
        return self.tag in ADJECTIVE_TAGS


@dataclass(frozen=True, slots=True)
class AnnotatedBlock:
    block: Block
    tokens: tuple[Token, ...]
    # Token index ranges [start, end).
    sentences: tuple[tuple[int, int], ...]
    noun_chunks: tuple[tuple[int, int], ...]

    @property
    def text(self) -> str:
        return self.block.normalized_text

    def sentence_span(self, sentence: int) -> tuple[int, int]:
        """Character span of a sentence within the block text."""
        first, last = self.sentences[sentence]
        return self.tokens[first].start, self.tokens[last - 1].end


@dataclass(frozen=True, slots=True)
class AnnotatedDocument:
    document: IngestedDocument
    blocks: tuple[AnnotatedBlock, ...]
    word_count: int
    model_version: str


type ProgressCallback = Callable[[int], None]


def model_version() -> str:
    try:
        return f"{MODEL_NAME}-{metadata.version(MODEL_NAME)}"
    except metadata.PackageNotFoundError as exc:
        raise ModelNotInstalledError(
            f"The spaCy model {MODEL_NAME!r} is not installed. Run `uv sync` (it is pinned in "
            "pyproject.toml); models are never downloaded at runtime."
        ) from exc


@functools.cache
def load_pipeline() -> Any:
    import spacy  # noqa: PLC0415 - heavy import, only needed when analysis actually runs

    model_version()  # fail with an actionable message if the package is missing
    started = time.perf_counter()
    nlp = spacy.load(MODEL_NAME, exclude=list(_EXCLUDED_PIPES))
    logger.info(
        "spaCy pipeline loaded.",
        extra={"model": MODEL_NAME, "seconds": round(time.perf_counter() - started, 3)},
    )
    return nlp


_INVARIANT_PLURALS = frozenset({"species", "series", "news", "means"})


def _regular_singular(plural: str) -> str | None:
    if len(plural) < 3 or not plural.endswith("s") or plural.endswith(("ss", "us")):
        return None
    if plural.endswith("ies") and len(plural) > 4:
        return plural[:-3] + "y"
    if plural.endswith(("ches", "shes", "sses", "xes", "zzes")):
        return plural[:-2]
    if plural.endswith("zes") and len(plural) > 4:
        return plural[:-2]
    # "taxis" -> "taxi"; leave Greek singulars such as "axis" and "basis" unchanged unless
    # the stem is a common word.
    if plural.endswith("is"):
        stem = plural[:-1]
        return stem if _is_common_word(stem) else None
    return plural[:-1]


@functools.cache
def _zipf(word: str) -> float:
    from wordfreq import zipf_frequency  # noqa: PLC0415 - loads frequency tables lazily

    return float(zipf_frequency(word, "en"))


def _is_common_word(word: str) -> bool:
    return _zipf(word) >= 3.0


def normalize_lemma(lower: str, lemma: str) -> str:
    # Field names ending in "-ics" (mechanics, physics) and invariant nouns ending in "-ies"
    # (species, series) are not plurals; real "-ies" plurals lemmatize to "-y" (bodies -> body).
    if lower.endswith(("ics", "ies")) and lemma == lower[:-1]:
        return lower
    # spaCy sometimes returns another plural ("taxes" -> "taxis"). Fall back to the regular
    # singular only when that singular is a common word and the spaCy lemma is itself a plural.
    if (
        lemma != lower
        and _regular_singular(lemma) is not None
        and lower not in _INVARIANT_PLURALS
        and re.fullmatch(r"[a-z]+", lower)
    ):
        singular = _regular_singular(lower)
        if singular and singular != lemma and _is_common_word(singular):
            return singular
    # Keep the surface form when lemmatization jumps to a much rarer word (data -> datum).
    # Regular plurals stay lemmatized because the singular is the common form (taxes -> tax).
    if lemma != lower and _zipf(lower) >= _zipf(lemma) + 1.5:
        return lower
    return lemma


def _convert(doc: Any, block: Block, word_offset: int) -> tuple[AnnotatedBlock, int]:
    """Convert a spaCy Doc; token indices stay identical to spaCy's (heads, spans)."""
    sentences = tuple((sentence.start, sentence.end) for sentence in doc.sents)
    sentence_of = [0] * len(doc)
    for number, (start, end) in enumerate(sentences):
        sentence_of[start:end] = [number] * (end - start)
    tokens: list[Token] = []
    words_seen = word_offset
    for token in doc:
        is_word = not (token.is_punct or token.is_space)
        tokens.append(
            Token(
                text=token.text,
                lower=token.lower_,
                lemma=normalize_lemma(token.lower_, token.lemma_.lower()),
                tag=token.tag_,
                dep=token.dep_,
                head=token.head.i,
                start=token.idx,
                end=token.idx + len(token.text),
                sentence=sentence_of[token.i],
                word_index=words_seen if is_word else max(words_seen - 1, word_offset),
                is_stop=token.is_stop,
                is_alpha=token.is_alpha,
            )
        )
        words_seen += is_word
    annotated = AnnotatedBlock(
        block=block,
        tokens=tuple(tokens),
        sentences=sentences,
        noun_chunks=tuple((chunk.start, chunk.end) for chunk in doc.noun_chunks),
    )
    return annotated, words_seen


def _harmonize_proper_noun_lemmas(blocks: list[AnnotatedBlock]) -> list[AnnotatedBlock]:
    """Give proper-noun tokens the lemma the same word has as a common noun elsewhere.

    Title-case headings ("Eigenvalues and Eigenvectors") are tagged as proper nouns, whose
    lemma is the surface form; without this, heading mentions would not match body mentions.
    """
    noun_lemmas: dict[str, str] = {}
    for block in blocks:
        for token in block.tokens:
            if token.tag in {"NN", "NNS"}:
                noun_lemmas.setdefault(token.lower, token.lemma)
    known = set(noun_lemmas.values())

    def lemma_for(token: Token) -> str:
        if token.lower in noun_lemmas:
            return noun_lemmas[token.lower]
        if token.lower.endswith("s") and token.lower[:-1] in known:
            return token.lower[:-1]
        return token.lemma

    result: list[AnnotatedBlock] = []
    for block in blocks:
        if not any(t.tag in PROPER_NOUN_TAGS and lemma_for(t) != t.lemma for t in block.tokens):
            result.append(block)
            continue
        tokens = tuple(
            dataclasses.replace(token, lemma=lemma_for(token))
            if token.tag in PROPER_NOUN_TAGS
            else token
            for token in block.tokens
        )
        result.append(dataclasses.replace(block, tokens=tokens))
    return result


def annotate_texts(texts: Sequence[str], *, nlp: Any = None) -> list[Any]:
    """Annotate short standalone strings (e.g. configured term lists) with the same model."""
    nlp = nlp or load_pipeline()
    return list(nlp.pipe(texts))


def annotate(
    document: IngestedDocument,
    *,
    nlp: Any = None,
    batch_size: int = 64,
    progress: ProgressCallback | None = None,
) -> AnnotatedDocument:
    nlp = nlp or load_pipeline()
    blocks = [block for block in document.blocks if block.kind in ANALYZED_BLOCK_KINDS]
    max_length = nlp.max_length
    texts = [block.normalized_text[:max_length] for block in blocks]
    truncated = sum(1 for block in blocks if len(block.normalized_text) > max_length)
    if truncated:
        logger.warning("Truncated over-long blocks for annotation.", extra={"blocks": truncated})

    started = time.perf_counter()
    annotated: list[AnnotatedBlock] = []
    word_offset = 0
    report_every = max(len(blocks) // 20, 1)
    for number, (doc, block) in enumerate(
        zip(nlp.pipe(texts, batch_size=batch_size), blocks, strict=True), start=1
    ):
        result, word_offset = _convert(doc, block, word_offset)
        annotated.append(result)
        if progress is not None and number % report_every == 0:
            progress(int(number * 100 / len(blocks)))
    annotated = _harmonize_proper_noun_lemmas(annotated)
    logger.info(
        "Annotation finished.",
        extra={
            "blocks": len(blocks),
            "words": word_offset,
            "seconds": round(time.perf_counter() - started, 3),
        },
    )
    return AnnotatedDocument(
        document=document,
        blocks=tuple(annotated),
        word_count=word_offset,
        model_version=model_version(),
    )

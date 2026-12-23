import re

from engine.analysis.annotation import AnnotatedBlock, Token
from engine.analysis.context import AnalysisContext
from engine.analysis.explanations import BACK_REFERENCE
from engine.analysis.rules import clamp, severity_for
from engine.analysis.schemas import Evidence, EvidenceBasis, Finding


class UnresolvedBackReferenceRule:
    """A back-reference ("recall that", "as discussed earlier") to a concept that was not
    explained earlier in reading order.

    The recalled concept is the first one mentioned after the cue in the same sentence:
    in "Recall that velocity has a direction", velocity is recalled, not direction.
    """

    identifier = "UNRESOLVED_BACK_REFERENCE"
    version = "1.0"

    def evaluate(self, context: AnalysisContext) -> list[Finding]:
        findings: list[Finding] = []
        for block in context.annotated.blocks:
            indices = context.occurrences_by_block.get(block.block.position, ())
            if not indices:
                continue
            for cue in BACK_REFERENCE.finditer(block.text):
                cue_word = self._word_at(block.tokens, cue.end())
                index = self._recalled(context, block, indices, cue, cue_word)
                if index is None:
                    continue
                concept = context.concepts[context.occurrences[index].concept]
                explanation = concept.first_explanation
                if concept.is_assumed or (explanation is not None and explanation < index):
                    continue
                if not concept.diagnostic:
                    continue
                findings.append(self._finding(context, block, cue, cue_word, index))
        return findings

    @staticmethod
    def _recalled(
        context: AnalysisContext,
        block: AnnotatedBlock,
        indices: tuple[int, ...],
        cue: re.Match[str],
        cue_word: int,
    ) -> int | None:
        occurrences = context.occurrences
        window = context.config.back_reference_window_words
        sentence_of = {token.word_index: token.sentence for token in block.tokens}
        cue_sentence = sentence_of.get(cue_word)
        candidates = [
            i
            for i in indices
            if occurrences[i].start >= cue.end()
            and occurrences[i].word_index - cue_word <= window
            and sentence_of.get(occurrences[i].word_index) == cue_sentence
        ]
        return min(candidates, key=lambda i: occurrences[i].start, default=None)

    def _finding(
        self,
        context: AnalysisContext,
        block: AnnotatedBlock,
        cue: re.Match[str],
        cue_word: int,
        index: int,
    ) -> Finding:
        occurrences = context.occurrences
        occurrence = occurrences[index]
        concept = context.concepts[occurrence.concept]
        explanation = concept.first_explanation
        window = context.config.back_reference_window_words
        score = clamp(
            (0.75 if explanation is not None else 0.6)
            + 0.1 * context.normalized_significance(concept.index)
            - 0.15 * min((occurrence.word_index - cue_word) / window, 1.0)
        )
        name = concept.canonical_name
        evidence = [
            Evidence(
                basis=EvidenceBasis.OBSERVED,
                kind="back_reference_cue",
                description="Back-reference phrase.",
                block_position=block.block.position,
                start=cue.start(),
                end=cue.end(),
                section_index=block.block.section_index,
            ),
            Evidence(
                basis=EvidenceBasis.OBSERVED,
                kind="referenced_concept",
                description=f"Mention of \u201c{name}\u201d after the cue.",
                block_position=occurrence.block_position,
                start=occurrence.start,
                end=occurrence.end,
                section_index=occurrence.section_index,
            ),
        ]
        if explanation is None:
            later = " No explanation was detected anywhere in the document."
        else:
            target = occurrences[explanation]
            later = (
                " Its first likely explanation appears later, in "
                f"{context.section_label(target.section_index)}."
            )
            evidence.append(
                Evidence(
                    basis=EvidenceBasis.HEURISTIC,
                    kind="first_explanation",
                    description="First likely explanation (after the reference).",
                    block_position=target.block_position,
                    start=target.start,
                    end=target.end,
                    section_index=target.section_index,
                )
            )
        return Finding(
            rule=self.identifier,
            rule_version=self.version,
            severity=severity_for(score),
            evidence_score=score,
            title=f"Back-reference to \u201c{name}\u201d has no earlier explanation",
            description=(
                f"The phrase \u201c{cue.group(0)}\u201d in "
                f"{context.section_label(block.block.section_index)} asks the reader to "
                f"recall \u201c{name}\u201d, but it was not explained earlier.{later}"
            ),
            dedup_key=f"{self.identifier}:{block.block.position}:{occurrence.start}",
            section_index=block.block.section_index,
            block_position=block.block.position,
            concept=concept.index,
            evidence=tuple(evidence),
        )

    @staticmethod
    def _word_at(tokens: tuple[Token, ...], offset: int) -> int:
        """Global word index of the last token that starts before ``offset``."""
        word = tokens[0].word_index if tokens else 0
        for token in tokens:
            if token.start >= offset:
                break
            word = token.word_index
        return word

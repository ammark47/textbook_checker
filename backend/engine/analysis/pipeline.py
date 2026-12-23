"""End-to-end analysis of an ingested document. Pure: no I/O besides loading the NLP model."""

import dataclasses
import logging
import time
from collections.abc import Callable
from typing import Any

from engine.analysis import ENGINE_VERSION
from engine.analysis.annotation import annotate, model_version
from engine.analysis.concepts import extract_concepts, term_keys
from engine.analysis.configuration import AnalysisConfiguration
from engine.analysis.context import AnalysisContext, is_teaching_section
from engine.analysis.dependencies import prerequisite_edges, related_edges
from engine.analysis.explanations import (
    concepts_introduced_in_definiens,
    demote_undeveloped_headings,
    promote_cross_sentence_definitions,
)
from engine.analysis.occurrences import track_occurrences
from engine.analysis.profiles import build_concepts, drop_unmatched
from engine.analysis.relations import compute_relations
from engine.analysis.rules import run_rules
from engine.analysis.schemas import AnalysisResult, SectionScore
from engine.analysis.scoring import BurdenScorer, ScoringOutput
from engine.analysis.scoring.agrawal2012 import Agrawal2012Scorer
from engine.analysis.scoring.baseline import BaselineScorer
from engine.ingestion.schemas import IngestedDocument

logger = logging.getLogger(__name__)

type StageProgress = Callable[[str, int], None]

SCORERS: dict[str, Callable[[], BurdenScorer]] = {
    "agrawal2012": Agrawal2012Scorer,
    "baseline": BaselineScorer,
}


def analyze(
    document: IngestedDocument,
    config: AnalysisConfiguration | None = None,
    *,
    nlp: Any = None,
    progress: StageProgress | None = None,
) -> AnalysisResult:
    config = config or AnalysisConfiguration()
    timings: dict[str, float] = {}
    clock = time.perf_counter()

    def stage(name: str, percent: int) -> None:
        nonlocal clock
        now = time.perf_counter()
        timings[name] = round(now - clock, 4)
        clock = now
        if progress is not None:
            progress(name, percent)

    if progress is not None:
        progress("annotating", 0)
    annotated = annotate(
        document,
        nlp=nlp,
        progress=(lambda p: progress("annotating", p * 6 // 10)) if progress else None,
    )
    stage("annotating", 60)

    excluded = term_keys(config.excluded_concepts, nlp)
    assumed = term_keys(config.assumed_knowledge, nlp)
    entries = extract_concepts(annotated, config, excluded_keys=excluded, assumed_keys=assumed)
    stage("extracting_concepts", 70)

    raw_occurrences = promote_cross_sentence_definitions(
        annotated.blocks,
        demote_undeveloped_headings(annotated.blocks, track_occurrences(annotated, entries)),
    )
    entries, occurrence_list = drop_unmatched(entries, raw_occurrences)
    occurrences = tuple(occurrence_list)
    definiens_introduced = concepts_introduced_in_definiens(annotated.blocks, occurrences)
    stage("tracking_occurrences", 78)

    teaching = frozenset(
        section.index for section in document.sections if is_teaching_section(section)
    )
    relations = compute_relations(
        occurrences,
        len(entries),
        window_words=config.relatedness_window_words,
        min_sections=config.relatedness_min_sections,
        allowed_sections=teaching,
    )
    concepts = build_concepts(entries, occurrences, relations, assumed, teaching)
    prerequisites = tuple(prerequisite_edges(annotated, occurrences))
    stage("relating_concepts", 85)

    context = AnalysisContext(
        annotated=annotated,
        config=config,
        concepts=concepts,
        occurrences=occurrences,
        relations=relations,
        prerequisites=prerequisites,
        definiens_introduced=definiens_introduced,
    )
    outputs = {name: factory().score(context) for name, factory in SCORERS.items()}
    selected = outputs[config.scoring_method]
    section_scores = _section_scores(context, outputs, config.scoring_method, teaching)
    concepts = tuple(
        dataclasses.replace(
            c, attributed_burden=round(selected.concept_burden.get(c.index, 0.0), 6)
        )
        for c in concepts
    )
    stage("scoring", 92)

    findings = tuple(run_rules(dataclasses.replace(context, concepts=concepts)))
    stage("diagnosing", 98)

    dependencies = (
        *related_edges(relations, config.max_related_edges),
        *prerequisites,
    )
    teaching_burden = {
        name: round(
            sum(score for index, score in output.section_scores.items() if index in teaching),
            6,
        )
        for name, output in outputs.items()
    }
    statistics = {
        "words": annotated.word_count,
        "analyzed_blocks": len(annotated.blocks),
        "sections": len(document.sections),
        "concepts": len(concepts),
        "occurrences": len(occurrences),
        "related_pairs": len(relations.shared_sections),
        "related_pairs_persisted": min(len(relations.shared_sections), config.max_related_edges),
        "prerequisite_edges": len(prerequisites),
        "findings": len(findings),
        "findings_by_rule": _count_by_rule(findings),
        "book_burden": teaching_burden,
        "timings_seconds": timings,
    }
    logger.info(
        "Analysis finished.",
        extra={
            "concepts": len(concepts),
            "occurrences": len(occurrences),
            "findings": len(findings),
            "timings": timings,
        },
    )
    return AnalysisResult(
        engine_version=ENGINE_VERSION,
        model_version=model_version(),
        configuration=config,
        concepts=concepts,
        occurrences=occurrences,
        relations=tuple(relations.edges(config.max_related_edges)),
        dependencies=tuple(dependencies),
        section_scores=section_scores,
        findings=findings,
        book_burden=teaching_burden[config.scoring_method],
        statistics=statistics,
    )


def _section_scores(
    context: AnalysisContext,
    outputs: dict[str, ScoringOutput],
    method: str,
    teaching: frozenset[int],
) -> tuple[SectionScore, ...]:
    selected = outputs[method]
    teaching_scores = {
        section.index: (
            selected.section_scores.get(section.index, 0.0) if section.index in teaching else 0.0
        )
        for section in context.sections
    }
    total = sum(teaching_scores.values())
    ranked = sorted(
        context.sections,
        key=lambda s: (
            s.index not in teaching,
            -teaching_scores[s.index],
            s.index,
        ),
    )
    rank_of = {section.index: rank for rank, section in enumerate(ranked, start=1)}
    scores: list[SectionScore] = []
    for section in context.sections:
        components: dict[str, float] = {
            name: round(
                (
                    output.section_scores.get(section.index, 0.0)
                    if section.index in teaching or name != method
                    else 0.0
                ),
                6,
            )
            for name, output in outputs.items()
        }
        for name, value in outputs["baseline"].components.get(section.index, {}).items():
            components[f"baseline.{name}"] = value
        value = teaching_scores[section.index]
        scores.append(
            SectionScore(
                section_index=section.index,
                score=round(value, 6),
                share=round(value / total, 6) if total else 0.0,
                rank=rank_of[section.index],
                components=components,
                contributing_factors=tuple(selected.contributing.get(section.index, [])),
            )
        )
    return tuple(scores)


def _count_by_rule(findings: tuple[Any, ...]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for finding in findings:
        counts[finding.rule] = counts.get(finding.rule, 0) + 1
    return dict(sorted(counts.items()))

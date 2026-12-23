"""Concept dependency edges.

* RELATED: the paper's symmetric co-occurrence relation R(c), stored once per pair.
* PREREQUISITE (directed, prerequisite -> dependent), from two transparent sources:
  - EXPLICIT: a dependency phrase joins two mentions in one sentence
    ("A eigenvector *is defined in terms of* an eigenvalue", "X *requires* Y").
  - CANDIDATE: a concept used inside another concept's definition sentence
    ("A *basis* is a linearly independent *spanning set*": spanning set -> basis).

Directed edges are added strongest-first into a NetworkX DiGraph and an edge that would close a
cycle is skipped, so the prerequisite graph is always a DAG.
"""

import itertools
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field

import networkx as nx

from engine.analysis.annotation import AnnotatedDocument
from engine.analysis.relations import RelationIndex
from engine.analysis.schemas import (
    Dependency,
    DependencyStatus,
    Occurrence,
    OccurrenceType,
    RelationType,
)

_DETERMINER = r"(?:(?:the|a|an|its|their)\s+)?"
_OF_NOTION = r"(?:(?:knowledge|understanding|notion|concept|idea|theory) of\s+)?"
# Text between "<dependent> ... <prerequisite>".
_DEPENDENT_FIRST = re.compile(
    r"^\s*,?\s*(?:requires?|depends? (?:up)?on|builds? (?:up)?on|(?:is|are) based on|"
    r"rel(?:y|ies) on|assumes?|(?:is|are) defined (?:in terms of|using|by means of)|"
    r"(?:is|are) (?:a |an )?(?:special case|generali[sz]ation|extension|application|"
    r"consequence|type|kind) of|(?:is|are) derived from|follows from)\s+"
    + _DETERMINER
    + _OF_NOTION
    + _DETERMINER
    + r"$",
    re.IGNORECASE,
)
# Text between "<prerequisite> ... <dependent>".
_PREREQUISITE_FIRST = re.compile(
    r"^\s*,?\s*(?:(?:is|are) (?:a |an )?(?:prerequisites?|required|needed|necessary|"
    r"essential) (?:for|to|of|before)|underlies|underlie|(?:is|are) used to define|"
    r"leads? to)\s+(?:understanding |studying |learning |defining )?" + _DETERMINER + r"$",
    re.IGNORECASE,
)

EXPLICIT_SCORE = 0.8
DEFINITION_TERM_SCORE = 0.55
_MAX_EXAMPLES = 3
_STATUS_RANK = {DependencyStatus.CANDIDATE: 0, DependencyStatus.EXPLICIT: 1}


@dataclass(slots=True)
class _Edge:
    status: DependencyStatus
    method: str
    base_score: float
    examples: list[dict[str, int]] = field(default_factory=list)
    support: int = 0


def related_edges(relations: RelationIndex, limit: int) -> list[Dependency]:
    edges: list[Dependency] = []
    for relation in relations.edges(limit):
        edges.append(
            Dependency(
                prerequisite=relation.first,
                dependent=relation.second,
                relation_type=RelationType.RELATED,
                status=DependencyStatus.CANDIDATE,
                detection_method="cooccurrence_window",
                evidence_score=round(min(1.0, relation.shared_sections / 5), 4),
                evidence={"shared_sections": relation.shared_sections},
            )
        )
    return edges


def prerequisite_edges(
    annotated: AnnotatedDocument, occurrences: Sequence[Occurrence]
) -> list[Dependency]:
    blocks = {block.block.position: block for block in annotated.blocks}
    sentence_at: dict[int, dict[int, int]] = {}
    by_sentence: dict[tuple[int, int], list[Occurrence]] = defaultdict(list)
    for occurrence in occurrences:
        if occurrence.occurrence_type in {
            OccurrenceType.GLOSSARY,
            OccurrenceType.PREVIEW,
            OccurrenceType.INDEX,
        }:
            continue
        position = occurrence.block_position
        if position not in sentence_at:
            sentence_at[position] = {t.start: t.sentence for t in blocks[position].tokens}
        sentence = sentence_at[position].get(occurrence.start, 0)
        by_sentence[(position, sentence)].append(occurrence)

    edges: dict[tuple[int, int], _Edge] = {}

    def record(
        prerequisite: int,
        dependent: int,
        occurrence: Occurrence,
        *,
        status: DependencyStatus,
        method: str,
        score: float,
    ) -> None:
        if prerequisite == dependent:
            return
        edge = edges.get((prerequisite, dependent))
        strength = (_STATUS_RANK[status], score)
        if edge is None:
            edge = edges[(prerequisite, dependent)] = _Edge(status, method, score)
        elif strength > (_STATUS_RANK[edge.status], edge.base_score):
            edge.status, edge.method, edge.base_score = status, method, score
        edge.support += 1
        if len(edge.examples) < _MAX_EXAMPLES:
            edge.examples.append(
                {
                    "block_position": occurrence.block_position,
                    "start": occurrence.start,
                    "end": occurrence.end,
                }
            )

    for (position, _), items in by_sentence.items():
        text = blocks[position].text
        items.sort(key=lambda o: o.start)
        for left, right in itertools.pairwise(items):
            between = text[left.end : right.start]
            if _DEPENDENT_FIRST.match(between):
                prerequisite, dependent = right.concept, left.concept
            elif _PREREQUISITE_FIRST.match(between):
                prerequisite, dependent = left.concept, right.concept
            else:
                continue
            record(
                prerequisite,
                dependent,
                left,
                status=DependencyStatus.EXPLICIT,
                method="explicit_cue",
                score=EXPLICIT_SCORE,
            )
        for defined in items:
            if defined.occurrence_type != OccurrenceType.DEFINITION:
                continue
            for other in items:
                if other.start > defined.end and other.concept != defined.concept:
                    record(
                        other.concept,
                        defined.concept,
                        defined,
                        status=DependencyStatus.CANDIDATE,
                        method="definition_terms",
                        score=DEFINITION_TERM_SCORE,
                    )

    return _acyclic(edges)


def _acyclic(edges: dict[tuple[int, int], _Edge]) -> list[Dependency]:
    graph: nx.DiGraph = nx.DiGraph()
    accepted: list[Dependency] = []
    ranked = sorted(
        edges.items(),
        key=lambda item: (
            item[1].status != DependencyStatus.EXPLICIT,
            -item[1].base_score,
            -item[1].support,
            item[0],
        ),
    )
    for (prerequisite, dependent), edge in ranked:
        if (
            graph.has_node(dependent)
            and graph.has_node(prerequisite)
            and nx.has_path(graph, dependent, prerequisite)
        ):
            continue
        graph.add_edge(prerequisite, dependent)
        accepted.append(
            Dependency(
                prerequisite=prerequisite,
                dependent=dependent,
                relation_type=RelationType.PREREQUISITE,
                status=edge.status,
                detection_method=edge.method,
                evidence_score=round(min(0.95, edge.base_score + 0.05 * (edge.support - 1)), 4),
                evidence={"support": edge.support, "examples": edge.examples},
            )
        )
    return accepted

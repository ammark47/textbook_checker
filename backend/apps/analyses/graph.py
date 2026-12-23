"""Bounded concept-graph extraction for visualization.

A textbook graph can hold thousands of concepts and tens of thousands of edges, so the graph is
always built from a small seed (one concept, the concepts of one section, or the most
significant concepts) and expanded breadth-first up to ``depth`` hops. Node and edge counts are
capped and ``truncated`` tells the client when a cap was hit. Each hop costs one query.
"""

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from django.db.models import Q

from apps.analyses.models import AnalysisRun, Concept, ConceptDependency, ConceptOccurrence

MAX_DEPTH = 3
MAX_NODES = 300
MAX_EDGES = 2000


@dataclass(frozen=True, slots=True, kw_only=True)
class GraphQuery:
    concept_id: UUID | None = None
    section_id: UUID | None = None
    depth: int = 1
    min_evidence_score: float = 0.0
    relation_types: tuple[str, ...] = ("PREREQUISITE", "RELATED")
    max_nodes: int = 100


@dataclass(slots=True)
class Graph:
    nodes: list[dict[str, Any]] = field(default_factory=list)
    edges: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False


def build_graph(run: AnalysisRun, query: GraphQuery) -> Graph:
    max_nodes = min(query.max_nodes, MAX_NODES)
    edges = ConceptDependency.objects.filter(
        analysis_run=run,
        relation_type__in=query.relation_types,
        evidence_score__gte=query.min_evidence_score,
    )
    seeds, truncated = _seeds(run, query, max_nodes)
    selected: dict[UUID, int] = dict.fromkeys(seeds, 0)

    frontier = set(seeds)
    for hop in range(1, min(query.depth, MAX_DEPTH) + 1):
        if not frontier or len(selected) >= max_nodes:
            break
        neighbours = (
            edges.filter(
                Q(prerequisite_concept_id__in=frontier) | Q(dependent_concept_id__in=frontier)
            )
            .order_by("-evidence_score", "id")
            .values_list("prerequisite_concept_id", "dependent_concept_id")[:MAX_EDGES]
        )
        frontier = set()
        for pair in neighbours:
            for concept_id in pair:
                if concept_id in selected:
                    continue
                if len(selected) >= max_nodes:
                    truncated = True
                    break
                selected[concept_id] = hop
                frontier.add(concept_id)

    graph = Graph(truncated=truncated)
    concepts = Concept.objects.filter(analysis_run=run, pk__in=selected).only(
        "id",
        "canonical_name",
        "normalized_name",
        "significance_score",
        "occurrence_count",
        "explanation_status",
        "attributed_burden",
    )
    graph.nodes = [
        {
            "id": str(c.pk),
            "label": c.canonical_name,
            "normalized_name": c.normalized_name,
            "significance_score": c.significance_score,
            "occurrence_count": c.occurrence_count,
            "explanation_status": c.explanation_status,
            "attributed_burden": c.attributed_burden,
            "hops": selected[c.pk],
        }
        for c in sorted(concepts, key=lambda c: (selected[c.pk], -c.significance_score))
    ]
    edge_rows = list(
        edges.filter(prerequisite_concept_id__in=selected, dependent_concept_id__in=selected)
        .order_by("-evidence_score", "id")
        .values(
            "id",
            "prerequisite_concept_id",
            "dependent_concept_id",
            "relation_type",
            "status",
            "evidence_score",
        )[: MAX_EDGES + 1]
    )
    if len(edge_rows) > MAX_EDGES:
        graph.truncated = True
        edge_rows = edge_rows[:MAX_EDGES]
    graph.edges = [
        {
            "id": row["id"],
            "source": str(row["prerequisite_concept_id"]),
            "target": str(row["dependent_concept_id"]),
            "relation_type": row["relation_type"],
            "status": row["status"],
            "evidence_score": row["evidence_score"],
            "directed": row["relation_type"] == "PREREQUISITE",
        }
        for row in edge_rows
    ]
    return graph


def _seeds(run: AnalysisRun, query: GraphQuery, max_nodes: int) -> tuple[list[UUID], bool]:
    """Starting concepts and whether some were left out because of the node cap."""
    if query.concept_id is not None:
        return [query.concept_id], False
    concepts = Concept.objects.filter(analysis_run=run)
    if query.section_id is not None:
        in_section = ConceptOccurrence.objects.filter(
            analysis_run=run, text_block__section_id=query.section_id
        ).values("concept_id")
        concepts = concepts.filter(pk__in=in_section)
        limit = max_nodes
    else:
        # Overview: the most significant concepts, leaving room for their neighbours.
        limit = max(1, max_nodes // 4)
    ranked = list(
        concepts.order_by("-significance_score", "normalized_name").values_list("pk", flat=True)[
            : limit + 1
        ]
    )
    truncated = query.section_id is not None and len(ranked) > limit
    return ranked[:limit], truncated

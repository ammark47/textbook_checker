from typing import Any
from uuid import UUID

from django.db.models import QuerySet
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.analyses import selectors, services
from apps.analyses.api.serializers import (
    AnalysisRequestSerializer,
    AnalysisRunSerializer,
    ConceptDetailSerializer,
    ConceptQuerySerializer,
    ConceptSerializer,
    DependencySerializer,
    FindingQuerySerializer,
    FindingReviewSerializer,
    FindingSerializer,
    GraphQuerySerializer,
    GraphSerializer,
    OccurrenceSerializer,
    SectionQuerySerializer,
    SectionRefSerializer,
    SectionScoreSerializer,
)
from apps.analyses.graph import GraphQuery, build_graph
from apps.analyses.models import AnalysisRun, Concept, Finding, ReviewStatus, SectionScore
from apps.analyses.selectors import FindingFilters
from apps.core.api.pagination import StandardPagination
from apps.documents import selectors as document_selectors

# Bounds for the nested lists of the concept detail; occurrences are paginated instead.
_DETAIL_LIMIT = 25


def _query(serializer_class: type[Any], request: Request) -> dict[str, Any]:
    serializer = serializer_class(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


class DocumentAnalysesView(generics.ListAPIView[AnalysisRun]):
    """Historical analysis runs of a document, newest first."""

    serializer_class = AnalysisRunSerializer

    def get_queryset(self) -> QuerySet[AnalysisRun]:
        document = document_selectors.get_document(self.request.user, self.kwargs["document_id"])
        return selectors.analyses_of(document)

    @extend_schema(
        request=AnalysisRequestSerializer,
        responses={202: AnalysisRunSerializer, 200: AnalysisRunSerializer},
        description=(
            "Request an analysis. Returns 202 with a new queued run, or 200 with an existing "
            "run: the cached successful result for identical inputs (unless `force`), or an "
            "identical analysis that is already queued or running."
        ),
    )
    def post(self, request: Request, document_id: UUID) -> Response:
        document = document_selectors.get_document(request.user, document_id)
        payload = AnalysisRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        run, created = services.request_analysis(
            document=document,
            ingestion_run_id=payload.validated_data.get("ingestion_run_id"),
            configuration=payload.validated_data["configuration"],
            force=payload.validated_data["force"],
        )
        return Response(
            AnalysisRunSerializer(run).data,
            status=status.HTTP_202_ACCEPTED if created else status.HTTP_200_OK,
        )


class AnalysisRunDetailView(APIView):
    @extend_schema(responses=AnalysisRunSerializer)
    def get(self, request: Request, analysis_run_id: UUID) -> Response:
        run = selectors.get_analysis_run(request.user, analysis_run_id)
        return Response(AnalysisRunSerializer(run).data)


class FindingListView(generics.ListAPIView[Finding]):
    serializer_class = FindingSerializer

    @extend_schema(parameters=[FindingQuerySerializer])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    def get_queryset(self) -> QuerySet[Finding]:
        run = selectors.get_successful_analysis_run(
            self.request.user, self.kwargs["analysis_run_id"]
        )
        query = _query(FindingQuerySerializer, self.request)
        return selectors.findings_of(
            run,
            FindingFilters(
                severities=query["severity"],
                finding_types=query["finding_type"],
                review_statuses=query["review_status"],
                concept_id=query.get("concept"),
                section_id=query.get("section"),
                min_evidence_score=query.get("min_evidence_score"),
                ordering=query["ordering"],
            ),
        )


class FindingDetailView(APIView):
    @extend_schema(responses=FindingSerializer)
    def get(self, request: Request, finding_id: UUID) -> Response:
        return Response(FindingSerializer(selectors.get_finding(request.user, finding_id)).data)

    @extend_schema(
        request=FindingReviewSerializer,
        responses=FindingSerializer,
        description="Confirm, dismiss, or reset (PENDING) a finding.",
    )
    def patch(self, request: Request, finding_id: UUID) -> Response:
        finding = selectors.get_finding(request.user, finding_id)
        payload = FindingReviewSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        finding = services.review_finding(
            finding=finding,
            reviewer=request.user,  # type: ignore[arg-type]
            review_status=ReviewStatus(payload.validated_data["review_status"]),
            note=payload.validated_data.get("review_note"),
        )
        return Response(FindingSerializer(finding).data)


class ConceptListView(generics.ListAPIView[Concept]):
    serializer_class = ConceptSerializer

    @extend_schema(parameters=[ConceptQuerySerializer])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    def get_queryset(self) -> QuerySet[Concept]:
        run = selectors.get_successful_analysis_run(
            self.request.user, self.kwargs["analysis_run_id"]
        )
        query = _query(ConceptQuerySerializer, self.request)
        return selectors.concepts_of(
            run,
            explanation_statuses=query["explanation_status"],
            search=query["search"],
            ordering=query["ordering"],
        )


class ConceptDetailView(APIView):
    @extend_schema(
        responses=ConceptDetailSerializer,
        description=(
            "Concept metadata with its explanations, strongest prerequisite/dependent/related "
            f"edges and findings (each capped at {_DETAIL_LIMIT}), and occurrences paginated "
            "by `page`/`page_size`."
        ),
    )
    def get(self, request: Request, analysis_run_id: UUID, concept_id: UUID) -> Response:
        run = selectors.get_successful_analysis_run(request.user, analysis_run_id)
        concept = selectors.get_concept(run, concept_id)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(selectors.occurrences_of(concept), request, view=self)
        occurrences = paginator.get_paginated_response(
            OccurrenceSerializer(page, many=True).data
        ).data
        edges = selectors.dependencies_of(concept, _DETAIL_LIMIT)
        findings = selectors.findings_of(run, FindingFilters(concept_id=concept.pk))
        return Response(
            {
                "concept": ConceptSerializer(concept).data,
                "key_section": (
                    SectionRefSerializer(concept.key_section).data
                    if concept.key_section is not None
                    else None
                ),
                "explanations": OccurrenceSerializer(
                    selectors.explanations_of(concept, _DETAIL_LIMIT), many=True
                ).data,
                **{
                    name: DependencySerializer(items, many=True).data
                    for name, items in edges.items()
                },
                "findings": FindingSerializer(findings[:_DETAIL_LIMIT], many=True).data,
                "occurrences": occurrences,
            }
        )


class SectionScoreListView(generics.ListAPIView[SectionScore]):
    serializer_class = SectionScoreSerializer

    @extend_schema(parameters=[SectionQuerySerializer])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    def get_queryset(self) -> QuerySet[SectionScore]:
        run = selectors.get_successful_analysis_run(
            self.request.user, self.kwargs["analysis_run_id"]
        )
        query = _query(SectionQuerySerializer, self.request)
        return selectors.section_scores_of(run, ordering=query["ordering"])


class ConceptGraphView(APIView):
    @extend_schema(
        parameters=[
            GraphQuerySerializer,
            OpenApiParameter("relation_type", OpenApiTypes.STR, description="Comma-separated."),
        ],
        responses=GraphSerializer,
        description=(
            "A bounded concept graph: seeded by `concept`, by the concepts of `section`, or by "
            "the most significant concepts, then expanded `depth` hops. Never returns the "
            "whole graph; `truncated` reports when limits applied."
        ),
    )
    def get(self, request: Request, analysis_run_id: UUID) -> Response:
        run = selectors.get_successful_analysis_run(request.user, analysis_run_id)
        query = _query(GraphQuerySerializer, request)
        if (concept_id := query.get("concept")) is not None:
            selectors.get_concept(run, concept_id)
        if (section_id := query.get("section")) is not None:
            selectors.ensure_section_in(run, section_id)
        graph_query = GraphQuery(
            concept_id=concept_id,
            section_id=section_id,
            depth=query["depth"],
            min_evidence_score=query["min_evidence_score"],
            relation_types=tuple(query["relation_type"]) or ("PREREQUISITE", "RELATED"),
            max_nodes=query["max_nodes"],
        )
        graph = build_graph(run, graph_query)
        return Response(
            {
                "nodes": graph.nodes,
                "edges": graph.edges,
                "truncated": graph.truncated,
                "parameters": {
                    "concept": str(concept_id) if concept_id else None,
                    "section": str(section_id) if section_id else None,
                    "depth": graph_query.depth,
                    "min_evidence_score": graph_query.min_evidence_score,
                    "relation_types": list(graph_query.relation_types),
                    "max_nodes": graph_query.max_nodes,
                },
            }
        )

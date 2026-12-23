"""Owner-scoped reads for analysis runs and their results.

Every lookup starts from the authenticated user, so nested identifiers (an analysis of another
user's document, a finding of another user's analysis) always resolve to "not found".
"""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
from django.db.models import (
    Case,
    Count,
    IntegerField,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce

from apps.analyses.exceptions import AnalysisNotReady
from apps.analyses.models import (
    AnalysisRun,
    Concept,
    ConceptDependency,
    ConceptOccurrence,
    Finding,
    OccurrenceType,
    SectionScore,
)
from apps.core.exceptions import ResourceNotFound
from apps.core.models import ProcessingStatus
from apps.documents.models import Document, Section

User = AbstractBaseUser | AnonymousUser

EXPLAINING_TYPES = (
    OccurrenceType.DEFINITION,
    OccurrenceType.EXPLANATION,
    OccurrenceType.GLOSSARY,
)


def analysis_runs_for(user: User) -> QuerySet[AnalysisRun]:
    return AnalysisRun.objects.filter(document__owner_id=user.pk)


def analyses_of(document: Document) -> QuerySet[AnalysisRun]:
    return AnalysisRun.objects.filter(document=document).order_by("-created_at", "-id")


def get_analysis_run(user: User, analysis_run_id: UUID) -> AnalysisRun:
    try:
        return analysis_runs_for(user).get(pk=analysis_run_id)
    except AnalysisRun.DoesNotExist as exc:
        raise ResourceNotFound("Analysis not found.") from exc


def get_successful_analysis_run(user: User, analysis_run_id: UUID) -> AnalysisRun:
    run = get_analysis_run(user, analysis_run_id)
    if run.status != ProcessingStatus.SUCCEEDED:
        raise AnalysisNotReady(
            f"Analysis is {run.status}; results are only available after it succeeds.",
            details={"status": run.status, "progress": run.progress},
        )
    return run


# ---------------------------------------------------------------- findings


@dataclass(frozen=True, slots=True, kw_only=True)
class FindingFilters:
    severities: Sequence[str] = ()
    finding_types: Sequence[str] = ()
    concept_id: UUID | None = None
    section_id: UUID | None = None
    review_statuses: Sequence[str] = ()
    min_evidence_score: float | None = None
    ordering: str = "-evidence_score"


FINDING_ORDERINGS = {
    "-evidence_score": ("-evidence_score", "id"),
    "evidence_score": ("evidence_score", "id"),
    "-severity": ("-severity_rank", "-evidence_score", "id"),
    "severity": ("severity_rank", "-evidence_score", "id"),
    "section": ("primary_section__position", "-evidence_score", "id"),
    "-created_at": ("-created_at", "id"),
}
_SEVERITY_RANK = {"INFO": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3}


def findings_of(run: AnalysisRun, filters: FindingFilters | None = None) -> QuerySet[Finding]:
    filters = filters or FindingFilters()
    queryset = Finding.objects.filter(analysis_run=run).select_related(
        "concept", "primary_section", "reviewed_by"
    )
    if filters.severities:
        queryset = queryset.filter(severity__in=filters.severities)
    if filters.finding_types:
        queryset = queryset.filter(finding_type__in=filters.finding_types)
    if filters.concept_id is not None:
        queryset = queryset.filter(concept_id=filters.concept_id)
    if filters.section_id is not None:
        queryset = queryset.filter(primary_section_id=filters.section_id)
    if filters.review_statuses:
        queryset = queryset.filter(review_status__in=filters.review_statuses)
    if filters.min_evidence_score is not None:
        queryset = queryset.filter(evidence_score__gte=filters.min_evidence_score)
    ordering = FINDING_ORDERINGS[filters.ordering]
    if any("severity_rank" in field for field in ordering):
        queryset = queryset.annotate(
            severity_rank=Case(
                *(When(severity=name, then=Value(rank)) for name, rank in _SEVERITY_RANK.items()),
                output_field=IntegerField(),
            )
        )
    return queryset.order_by(*ordering)


def get_finding(user: User, finding_id: UUID) -> Finding:
    try:
        return (
            Finding.objects.filter(analysis_run__document__owner_id=user.pk)
            .select_related("concept", "primary_section", "reviewed_by")
            .get(pk=finding_id)
        )
    except Finding.DoesNotExist as exc:
        raise ResourceNotFound("Finding not found.") from exc


# ---------------------------------------------------------------- concepts


CONCEPT_ORDERINGS = {
    "-significance": ("-significance_score", "normalized_name"),
    "-attributed_burden": ("-attributed_burden", "normalized_name"),
    "-occurrence_count": ("-occurrence_count", "normalized_name"),
    "name": ("normalized_name",),
}


def concepts_of(
    run: AnalysisRun,
    *,
    explanation_statuses: Sequence[str] = (),
    search: str = "",
    ordering: str = "-significance",
) -> QuerySet[Concept]:
    queryset = Concept.objects.filter(analysis_run=run)
    if explanation_statuses:
        queryset = queryset.filter(explanation_status__in=explanation_statuses)
    if search:
        queryset = queryset.filter(
            Q(normalized_name__icontains=search) | Q(aliases__contains=[search.lower()])
        )
    return queryset.order_by(*CONCEPT_ORDERINGS[ordering])


def get_concept(run: AnalysisRun, concept_id: UUID) -> Concept:
    try:
        return Concept.objects.select_related("key_section").get(analysis_run=run, pk=concept_id)
    except Concept.DoesNotExist as exc:
        raise ResourceNotFound("Concept not found.") from exc


def occurrences_of(concept: Concept) -> QuerySet[ConceptOccurrence]:
    return (
        ConceptOccurrence.objects.filter(concept=concept)
        .select_related("text_block__section")
        .order_by("text_block__position", "start_offset")
    )


def explanations_of(concept: Concept, limit: int) -> list[ConceptOccurrence]:
    return list(occurrences_of(concept).filter(occurrence_type__in=EXPLAINING_TYPES)[:limit])


def dependencies_of(concept: Concept, limit: int) -> dict[str, list[ConceptDependency]]:
    """Prerequisites, dependents, and related concepts, strongest first, each bounded."""
    edges = ConceptDependency.objects.filter(
        analysis_run_id=concept.analysis_run_id
    ).select_related("prerequisite_concept", "dependent_concept")
    ordering = ("-evidence_score", "id")
    return {
        "prerequisites": list(
            edges.filter(dependent_concept=concept, relation_type="PREREQUISITE").order_by(
                *ordering
            )[:limit]
        ),
        "dependents": list(
            edges.filter(prerequisite_concept=concept, relation_type="PREREQUISITE").order_by(
                *ordering
            )[:limit]
        ),
        "related": list(
            edges.filter(
                Q(prerequisite_concept=concept) | Q(dependent_concept=concept),
                relation_type="RELATED",
            ).order_by(*ordering)[:limit]
        ),
    }


# ---------------------------------------------------------------- sections


def ensure_section_in(run: AnalysisRun, section_id: UUID) -> None:
    """Reject section ids that belong to another ingestion run (or another user)."""
    if not Section.objects.filter(ingestion_run_id=run.ingestion_run_id, pk=section_id).exists():
        raise ResourceNotFound("Section not found in this analysis.")


SECTION_ORDERINGS = {
    "rank": ("rank",),
    "position": ("section__position",),
}


def section_scores_of(run: AnalysisRun, *, ordering: str = "rank") -> QuerySet[SectionScore]:
    finding_counts = (
        Finding.objects.filter(analysis_run=run, primary_section=OuterRef("section_id"))
        .order_by()
        .values("primary_section")
        .annotate(total=Count("id"))
        .values("total")
    )
    return (
        SectionScore.objects.filter(analysis_run=run)
        .select_related("section")
        .annotate(finding_count=Coalesce(Subquery(finding_counts), Value(0)))
        .order_by(*SECTION_ORDERINGS[ordering])
    )

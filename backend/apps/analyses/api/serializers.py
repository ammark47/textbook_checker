from typing import Any

from drf_spectacular.utils import inline_serializer
from rest_framework import serializers

from apps.analyses.graph import MAX_DEPTH, MAX_NODES
from apps.analyses.models import (
    AnalysisRun,
    Concept,
    ConceptDependency,
    ConceptOccurrence,
    ExplanationStatus,
    Finding,
    ReviewStatus,
    SectionScore,
    Severity,
)
from apps.analyses.selectors import CONCEPT_ORDERINGS, FINDING_ORDERINGS, SECTION_ORDERINGS
from apps.core.api.serializers import PROCESSING_RUN_FIELDS, ProcessingRunSerializer
from apps.documents.models import Section
from engine.analysis.configuration import RULE_IDENTIFIERS

_SNIPPET_RADIUS = 80

# ---------------------------------------------------------------- runs


class AnalysisRunSerializer(ProcessingRunSerializer):
    document_id = serializers.UUIDField(read_only=True)
    ingestion_run_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = AnalysisRun
        fields = (
            *PROCESSING_RUN_FIELDS,
            "document_id",
            "ingestion_run_id",
            "engine_version",
            "nlp_model_version",
            "configuration",
            "configuration_fingerprint",
            "summary_statistics",
        )
        read_only_fields = fields


class AnalysisRequestSerializer(serializers.Serializer[None]):
    ingestion_run_id = serializers.UUIDField(
        required=False,
        allow_null=True,
        help_text="Defaults to the most recent successful ingestion run of the document.",
    )
    configuration = serializers.DictField(
        required=False,
        default=dict,
        help_text=(
            "Analysis options, validated strictly: unknown keys and wrong types are rejected. "
            "Examples: assumed_knowledge, excluded_concepts, minimum_concept_frequency, "
            "enabled_rules, scoring_method."
        ),
    )
    force = serializers.BooleanField(
        default=False, help_text="Re-run even when identical cached results exist."
    )


# ---------------------------------------------------------------- shared nested shapes


class SectionRefSerializer(serializers.ModelSerializer[Section]):
    class Meta:
        model = Section
        fields = ("id", "heading", "section_number", "kind", "depth", "position", "word_count")
        read_only_fields = fields


class ConceptRefSerializer(serializers.ModelSerializer[Concept]):
    class Meta:
        model = Concept
        fields = ("id", "canonical_name", "normalized_name")
        read_only_fields = fields


# ---------------------------------------------------------------- findings


class FindingSerializer(serializers.ModelSerializer[Finding]):
    analysis_run_id = serializers.UUIDField(read_only=True)
    primary_section = SectionRefSerializer(read_only=True, allow_null=True)
    primary_text_block_id = serializers.UUIDField(read_only=True, allow_null=True)
    concept = ConceptRefSerializer(read_only=True, allow_null=True)
    reviewed_by = serializers.CharField(
        source="reviewed_by.get_username", read_only=True, allow_null=True, default=None
    )

    class Meta:
        model = Finding
        fields = (
            "id",
            "analysis_run_id",
            "rule_identifier",
            "rule_version",
            "finding_type",
            "severity",
            "evidence_score",
            "title",
            "description",
            "primary_section",
            "primary_text_block_id",
            "concept",
            "supporting_evidence",
            "review_status",
            "review_note",
            "reviewed_by",
            "reviewed_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class FindingReviewSerializer(serializers.Serializer[None]):
    review_status = serializers.ChoiceField(
        choices=ReviewStatus.choices,
        help_text="CONFIRMED or DISMISSED records a decision; PENDING resets the review.",
    )
    review_note = serializers.CharField(
        required=False, allow_blank=True, max_length=2000, trim_whitespace=True
    )


def _csv_choices(name: str, choices: list[str] | tuple[str, ...]) -> serializers.ListField:
    return serializers.ListField(
        child=serializers.ChoiceField(choices=list(choices)),
        required=False,
        default=list,
        help_text=f"Comma-separated {name}.",
    )


class CommaSeparatedMixin:
    """Accept ``?severity=HIGH,MEDIUM`` as well as repeated ``?severity=HIGH&severity=MEDIUM``."""

    list_fields: tuple[str, ...] = ()

    def to_internal_value(self, data: Any) -> Any:
        normalized: dict[str, Any] = {}
        for key in data:
            values = data.getlist(key) if hasattr(data, "getlist") else [data[key]]
            if key in self.list_fields:
                normalized[key] = [
                    item.strip() for value in values for item in str(value).split(",") if item
                ]
            else:
                normalized[key] = values[-1]
        return super().to_internal_value(normalized)  # type: ignore[misc]


class FindingQuerySerializer(CommaSeparatedMixin, serializers.Serializer[None]):
    list_fields = ("severity", "finding_type", "review_status")

    severity = _csv_choices("severities", Severity.values)
    finding_type = _csv_choices("finding types (rule identifiers)", RULE_IDENTIFIERS)
    review_status = _csv_choices("review statuses", ReviewStatus.values)
    concept = serializers.UUIDField(required=False)
    section = serializers.UUIDField(required=False)
    min_evidence_score = serializers.FloatField(required=False, min_value=0.0, max_value=1.0)
    ordering = serializers.ChoiceField(
        choices=list(FINDING_ORDERINGS), required=False, default="-evidence_score"
    )


# ---------------------------------------------------------------- concepts


class ConceptSerializer(serializers.ModelSerializer[Concept]):
    key_section_id = serializers.UUIDField(read_only=True, allow_null=True)
    first_occurrence_block_id = serializers.UUIDField(read_only=True, allow_null=True)
    first_explanation_block_id = serializers.UUIDField(read_only=True, allow_null=True)

    class Meta:
        model = Concept
        fields = (
            "id",
            "canonical_name",
            "normalized_name",
            "aliases",
            "significance_score",
            "occurrence_count",
            "explanation_status",
            "uses_before_explanation",
            "attributed_burden",
            "key_section_id",
            "first_occurrence_block_id",
            "first_explanation_block_id",
            "statistics",
        )
        read_only_fields = fields


class ConceptQuerySerializer(CommaSeparatedMixin, serializers.Serializer[None]):
    list_fields = ("explanation_status",)

    explanation_status = _csv_choices("explanation statuses", ExplanationStatus.values)
    search = serializers.CharField(required=False, max_length=100, default="")
    ordering = serializers.ChoiceField(
        choices=list(CONCEPT_ORDERINGS), required=False, default="-significance"
    )


class OccurrenceSerializer(serializers.ModelSerializer[ConceptOccurrence]):
    text_block_id = serializers.UUIDField(read_only=True)
    section = SectionRefSerializer(source="text_block.section", read_only=True)
    page_number = serializers.IntegerField(
        source="text_block.page_number", read_only=True, allow_null=True
    )
    excerpt = serializers.SerializerMethodField(
        help_text="Short excerpt of the normalized text around the occurrence."
    )

    class Meta:
        model = ConceptOccurrence
        fields = (
            "id",
            "text_block_id",
            "section",
            "page_number",
            "start_offset",
            "end_offset",
            "occurrence_type",
            "detection_method",
            "evidence_score",
            "excerpt",
        )
        read_only_fields = fields

    def get_excerpt(self, occurrence: ConceptOccurrence) -> str:
        text = occurrence.text_block.normalized_text
        start = max(occurrence.start_offset - _SNIPPET_RADIUS, 0)
        end = occurrence.end_offset + _SNIPPET_RADIUS
        prefix = "\u2026" if start > 0 else ""
        suffix = "\u2026" if end < len(text) else ""
        return f"{prefix}{text[start:end]}{suffix}"


class DependencySerializer(serializers.ModelSerializer[ConceptDependency]):
    prerequisite_concept = ConceptRefSerializer(read_only=True)
    dependent_concept = ConceptRefSerializer(read_only=True)

    class Meta:
        model = ConceptDependency
        fields = (
            "id",
            "prerequisite_concept",
            "dependent_concept",
            "relation_type",
            "status",
            "detection_method",
            "evidence_score",
            "supporting_evidence",
        )
        read_only_fields = fields


class ConceptDetailSerializer(serializers.Serializer[None]):
    concept = ConceptSerializer()
    key_section = SectionRefSerializer(allow_null=True)
    explanations = OccurrenceSerializer(many=True)
    prerequisites = DependencySerializer(many=True)
    dependents = DependencySerializer(many=True)
    related = DependencySerializer(many=True)
    findings = FindingSerializer(many=True)
    occurrences = serializers.DictField(
        help_text="Paginated occurrences (count, next, previous, results)."
    )


# ---------------------------------------------------------------- sections and graph


class SectionScoreSerializer(serializers.ModelSerializer[SectionScore]):
    section = SectionRefSerializer(read_only=True)
    finding_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = SectionScore
        fields = (
            "id",
            "section",
            "comprehension_burden_score",
            "burden_share",
            "rank",
            "component_scores",
            "contributing_factors",
            "finding_count",
        )
        read_only_fields = fields


class SectionQuerySerializer(serializers.Serializer[None]):
    ordering = serializers.ChoiceField(
        choices=list(SECTION_ORDERINGS), required=False, default="rank"
    )


class GraphQuerySerializer(CommaSeparatedMixin, serializers.Serializer[None]):
    list_fields = ("relation_type",)

    concept = serializers.UUIDField(required=False, help_text="Center the graph on a concept.")
    section = serializers.UUIDField(
        required=False, help_text="Start from the concepts occurring in a section."
    )
    depth = serializers.IntegerField(required=False, default=1, min_value=0, max_value=MAX_DEPTH)
    min_evidence_score = serializers.FloatField(
        required=False, default=0.0, min_value=0.0, max_value=1.0
    )
    relation_type = _csv_choices("relation types", ["PREREQUISITE", "RELATED"])
    max_nodes = serializers.IntegerField(
        required=False, default=100, min_value=1, max_value=MAX_NODES
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs.get("concept") and attrs.get("section"):
            raise serializers.ValidationError("Use either 'concept' or 'section', not both.")
        return attrs


# Declared inline because ``label`` and ``source`` (conventional graph-library keys) shadow
# attributes of DRF's Field class.
_GraphNode = inline_serializer(
    "GraphNode",
    {
        "id": serializers.UUIDField(),
        "label": serializers.CharField(),
        "normalized_name": serializers.CharField(),
        "significance_score": serializers.FloatField(),
        "occurrence_count": serializers.IntegerField(),
        "explanation_status": serializers.CharField(),
        "attributed_burden": serializers.FloatField(),
        "hops": serializers.IntegerField(help_text="Distance from the seed concepts."),
    },
    many=True,
)
_GraphEdge = inline_serializer(
    "GraphEdge",
    {
        "id": serializers.IntegerField(),
        "source": serializers.UUIDField(help_text="Prerequisite concept (or either end)."),
        "target": serializers.UUIDField(help_text="Dependent concept (or either end)."),
        "relation_type": serializers.CharField(),
        "status": serializers.CharField(),
        "evidence_score": serializers.FloatField(),
        "directed": serializers.BooleanField(),
    },
    many=True,
)


class GraphSerializer(serializers.Serializer[None]):
    nodes = _GraphNode
    edges = _GraphEdge
    truncated = serializers.BooleanField(
        help_text="True when node or edge limits cut the graph short."
    )
    parameters = serializers.DictField(help_text="The effective (validated) query parameters.")

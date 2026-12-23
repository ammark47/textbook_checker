"""Persistence for analysis runs and their immutable results.

Every result row carries the run identifiers it belongs to (``analysis_run``/``ingestion_run``)
so that composite foreign keys (migration ``0002_cross_run_integrity``) can guarantee that a
result never references a section, text block, or concept from an unrelated run.
"""

import uuid

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models

from apps.core.models import ACTIVE_STATUSES, ProcessingRun
from apps.documents.models import Document, IngestionRun, Section, TextBlock


class AnalysisErrorCode(models.TextChoices):
    INGESTION_NOT_READY = "INGESTION_NOT_READY", "Ingestion run is not successful"
    VERSION_MISMATCH = "VERSION_MISMATCH", "Engine or NLP model changed since queueing"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE", "NLP model is not installed"
    INTERRUPTED = "INTERRUPTED", "Processing was interrupted"
    TRANSIENT = "TRANSIENT", "Transient infrastructure failure"
    INTERNAL = "INTERNAL", "Unexpected internal error"


class AnalysisRun(ProcessingRun):
    document = models.ForeignKey(
        Document, on_delete=models.DB_CASCADE, related_name="analysis_runs"
    )
    ingestion_run = models.ForeignKey(
        IngestionRun, on_delete=models.DB_CASCADE, related_name="analysis_runs"
    )
    engine_version = models.CharField(max_length=32)
    nlp_model_version = models.CharField(max_length=64)
    configuration = models.JSONField(default=dict)
    configuration_fingerprint = models.CharField(max_length=64)
    summary_statistics = models.JSONField(default=dict, blank=True)

    class Meta(ProcessingRun.Meta):
        ordering = ["-created_at", "-id"]
        constraints = [
            *ProcessingRun.Meta.constraints,
            models.UniqueConstraint(
                fields=[
                    "ingestion_run",
                    "engine_version",
                    "nlp_model_version",
                    "configuration_fingerprint",
                ],
                condition=models.Q(status__in=ACTIVE_STATUSES),
                name="analysis_one_active_per_cache_key",
            ),
            models.UniqueConstraint(
                fields=["id", "ingestion_run"], name="analysis_id_ingestion_uniq"
            ),
        ]
        indexes = [
            models.Index(
                fields=[
                    "ingestion_run",
                    "engine_version",
                    "nlp_model_version",
                    "configuration_fingerprint",
                    "status",
                ],
                name="analysis_cache_key_idx",
            ),
            models.Index(fields=["document", "-created_at"], name="analysis_doc_created_idx"),
            models.Index(fields=["status", "heartbeat_at"], name="analysis_status_hb_idx"),
        ]

    def __str__(self) -> str:
        return f"Analysis {self.id} ({self.status})"


class ExplanationStatus(models.TextChoices):
    EXPLAINED = "EXPLAINED", "Explanation identified"
    DEFINED = "DEFINED", "Definition identified"
    GLOSSARY_ONLY = "GLOSSARY_ONLY", "Glossary entry only"
    UNEXPLAINED = "UNEXPLAINED", "No explanation identified"
    ASSUMED = "ASSUMED", "Assumed prior knowledge"


class Concept(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    analysis_run = models.ForeignKey(
        AnalysisRun, on_delete=models.DB_CASCADE, related_name="concepts"
    )
    ingestion_run = models.ForeignKey(IngestionRun, on_delete=models.DB_CASCADE, related_name="+")
    canonical_name = models.CharField(max_length=255)
    normalized_name = models.CharField(max_length=255)
    aliases = ArrayField(models.CharField(max_length=255), default=list, blank=True)
    significance_score = models.FloatField()
    occurrence_count = models.PositiveIntegerField()
    explanation_status = models.CharField(max_length=16, choices=ExplanationStatus.choices)
    uses_before_explanation = models.PositiveIntegerField(default=0)
    attributed_burden = models.FloatField(default=0.0)
    first_occurrence_block = models.ForeignKey(
        TextBlock, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    first_explanation_block = models.ForeignKey(
        TextBlock, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    key_section = models.ForeignKey(
        Section, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    statistics = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-significance_score", "normalized_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["analysis_run", "normalized_name"], name="concept_run_name_uniq"
            ),
            models.UniqueConstraint(fields=["id", "analysis_run"], name="concept_id_run_uniq"),
        ]
        indexes = [
            models.Index(
                fields=["analysis_run", "-significance_score"], name="concept_run_signif_idx"
            ),
        ]

    def __str__(self) -> str:
        return self.canonical_name


class OccurrenceType(models.TextChoices):
    MENTION = "MENTION", "Mention"
    DEFINITION = "DEFINITION", "Definition"
    EXPLANATION = "EXPLANATION", "Substantial explanation"
    EXAMPLE = "EXAMPLE", "Example"
    EXERCISE = "EXERCISE", "Exercise usage"
    CROSS_REFERENCE = "CROSS_REFERENCE", "Cross-reference"
    PREVIEW = "PREVIEW", "Introductory preview"
    GLOSSARY = "GLOSSARY", "Glossary entry"
    INDEX = "INDEX", "Index locator"


class ConceptOccurrence(models.Model):
    analysis_run = models.ForeignKey(
        AnalysisRun, on_delete=models.DB_CASCADE, related_name="occurrences"
    )
    ingestion_run = models.ForeignKey(IngestionRun, on_delete=models.DB_CASCADE, related_name="+")
    concept = models.ForeignKey(Concept, on_delete=models.DB_CASCADE, related_name="occurrences")
    text_block = models.ForeignKey(TextBlock, on_delete=models.DB_CASCADE, related_name="+")
    start_offset = models.PositiveIntegerField(help_text="Offset into TextBlock.normalized_text.")
    end_offset = models.PositiveIntegerField()
    occurrence_type = models.CharField(max_length=16, choices=OccurrenceType.choices)
    detection_method = models.CharField(max_length=64)
    evidence_score = models.FloatField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["concept", "text_block", "start_offset"], name="occurrence_position_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(end_offset__gt=models.F("start_offset")),
                name="occurrence_offsets_valid",
            ),
        ]
        indexes = [
            models.Index(fields=["text_block"], name="occurrence_block_idx"),
            models.Index(fields=["concept", "occurrence_type"], name="occurrence_concept_type_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.occurrence_type} [{self.start_offset}:{self.end_offset}]"


class RelationType(models.TextChoices):
    RELATED = "RELATED", "Related (symmetric co-occurrence, Agrawal et al. R(c))"
    PREREQUISITE = "PREREQUISITE", "Prerequisite (directed)"


class DependencyStatus(models.TextChoices):
    CANDIDATE = "CANDIDATE", "Candidate (algorithmically inferred)"
    EXPLICIT = "EXPLICIT", "Explicitly stated in the text"


class ConceptDependency(models.Model):
    """Directed edge prerequisite -> dependent.

    RELATED edges are symmetric and stored once with the lower concept UUID as prerequisite.
    """

    analysis_run = models.ForeignKey(
        AnalysisRun, on_delete=models.DB_CASCADE, related_name="dependencies"
    )
    prerequisite_concept = models.ForeignKey(
        Concept, on_delete=models.DB_CASCADE, related_name="dependent_edges"
    )
    dependent_concept = models.ForeignKey(
        Concept, on_delete=models.DB_CASCADE, related_name="prerequisite_edges"
    )
    relation_type = models.CharField(max_length=16, choices=RelationType.choices)
    status = models.CharField(max_length=16, choices=DependencyStatus.choices)
    detection_method = models.CharField(max_length=64)
    evidence_score = models.FloatField()
    supporting_evidence = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name_plural = "concept dependencies"
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "analysis_run",
                    "prerequisite_concept",
                    "dependent_concept",
                    "relation_type",
                ],
                name="dependency_edge_uniq",
            ),
            models.CheckConstraint(
                condition=~models.Q(prerequisite_concept=models.F("dependent_concept")),
                name="dependency_no_self_loop",
            ),
        ]
        indexes = [
            models.Index(
                fields=["analysis_run", "relation_type", "-evidence_score"],
                name="dependency_run_type_idx",
            ),
            models.Index(fields=["dependent_concept"], name="dependency_dependent_idx"),
        ]

    def __str__(self) -> str:
        return (
            f"{self.prerequisite_concept_id} -> {self.dependent_concept_id} ({self.relation_type})"
        )


class SectionScore(models.Model):
    analysis_run = models.ForeignKey(
        AnalysisRun, on_delete=models.DB_CASCADE, related_name="section_scores"
    )
    ingestion_run = models.ForeignKey(IngestionRun, on_delete=models.DB_CASCADE, related_name="+")
    section = models.ForeignKey(Section, on_delete=models.DB_CASCADE, related_name="+")
    comprehension_burden_score = models.FloatField()
    burden_share = models.FloatField(help_text="Fraction of total book burden (0-1).")
    rank = models.PositiveIntegerField()
    component_scores = models.JSONField(default=dict)
    contributing_factors = models.JSONField(default=list)

    class Meta:
        ordering = ["rank"]
        constraints = [
            models.UniqueConstraint(fields=["analysis_run", "section"], name="section_score_uniq"),
        ]
        indexes = [models.Index(fields=["analysis_run", "rank"], name="section_score_rank_idx")]

    def __str__(self) -> str:
        return f"Section {self.section_id}: {self.comprehension_burden_score:.3f}"


class Severity(models.TextChoices):
    INFO = "INFO", "Info"
    LOW = "LOW", "Low"
    MEDIUM = "MEDIUM", "Medium"
    HIGH = "HIGH", "High"


class ReviewStatus(models.TextChoices):
    PENDING = "PENDING", "Pending review"
    CONFIRMED = "CONFIRMED", "Confirmed"
    DISMISSED = "DISMISSED", "Dismissed"


class Finding(models.Model):
    """An editorial suggestion. Evidence references text blocks by id and offset; it never
    duplicates document text."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    analysis_run = models.ForeignKey(
        AnalysisRun, on_delete=models.DB_CASCADE, related_name="findings"
    )
    ingestion_run = models.ForeignKey(IngestionRun, on_delete=models.DB_CASCADE, related_name="+")
    rule_identifier = models.CharField(max_length=64)
    rule_version = models.CharField(max_length=16)
    finding_type = models.CharField(max_length=32)
    severity = models.CharField(max_length=8, choices=Severity.choices)
    evidence_score = models.FloatField(
        help_text="Heuristic strength of evidence in [0, 1]; not a calibrated probability."
    )
    title = models.CharField(max_length=300)
    description = models.TextField()
    primary_section = models.ForeignKey(
        Section, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    primary_text_block = models.ForeignKey(
        TextBlock, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="+"
    )
    concept = models.ForeignKey(
        Concept, null=True, blank=True, on_delete=models.DB_SET_NULL, related_name="findings"
    )
    dedup_key = models.CharField(max_length=128)
    supporting_evidence = models.JSONField(default=dict)
    review_status = models.CharField(
        max_length=16, choices=ReviewStatus.choices, default=ReviewStatus.PENDING
    )
    review_note = models.TextField(blank=True, default="")
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.DB_SET_NULL,
        related_name="+",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-evidence_score", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["analysis_run", "dedup_key"], name="finding_dedup_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(evidence_score__gte=0) & models.Q(evidence_score__lte=1),
                name="finding_evidence_score_range",
            ),
        ]
        indexes = [
            models.Index(fields=["analysis_run", "-evidence_score"], name="finding_run_score_idx"),
            models.Index(fields=["analysis_run", "severity"], name="finding_run_severity_idx"),
            models.Index(fields=["analysis_run", "finding_type"], name="finding_run_type_idx"),
            models.Index(fields=["analysis_run", "review_status"], name="finding_run_review_idx"),
            models.Index(fields=["concept"], name="finding_concept_idx"),
            models.Index(fields=["primary_section"], name="finding_section_idx"),
        ]

    def __str__(self) -> str:
        return self.title

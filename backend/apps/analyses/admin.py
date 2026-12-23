from django.contrib import admin

from apps.analyses.models import AnalysisRun, Concept, Finding
from apps.documents.admin import ReadOnlyAdmin


@admin.register(AnalysisRun)
class AnalysisRunAdmin(ReadOnlyAdmin):
    list_display = [
        "id",
        "document",
        "status",
        "current_stage",
        "progress",
        "engine_version",
        "configuration_fingerprint",
        "created_at",
    ]
    list_filter = ["status", "engine_version"]
    list_select_related = ["document"]


@admin.register(Concept)
class ConceptAdmin(ReadOnlyAdmin):
    list_display = [
        "canonical_name",
        "explanation_status",
        "significance_score",
        "occurrence_count",
        "analysis_run",
    ]
    list_filter = ["explanation_status"]
    search_fields = ["canonical_name", "normalized_name"]


@admin.register(Finding)
class FindingAdmin(ReadOnlyAdmin):
    list_display = ["title", "rule_identifier", "severity", "evidence_score", "review_status"]
    list_filter = ["rule_identifier", "severity", "review_status"]
    search_fields = ["title"]

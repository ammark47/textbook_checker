from django.contrib import admin
from django.http import HttpRequest

from apps.documents.models import Document, IngestionRun, Section


class ReadOnlyAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Processing results are immutable; admin is for inspection only."""

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ["title", "owner", "content_type", "file_size", "created_at"]
    list_filter = ["content_type"]
    search_fields = ["title", "original_filename", "checksum"]
    readonly_fields = [
        "id",
        "file",
        "original_filename",
        "content_type",
        "file_size",
        "checksum",
        "detected_language",
        "created_at",
        "updated_at",
    ]
    list_select_related = ["owner"]

    def has_add_permission(self, request: HttpRequest) -> bool:
        # Uploads must go through the validating service (API or ingest_document command).
        return False


@admin.register(IngestionRun)
class IngestionRunAdmin(ReadOnlyAdmin):
    list_display = [
        "id",
        "document",
        "status",
        "current_stage",
        "progress",
        "parser_version",
        "error_code",
        "created_at",
    ]
    list_filter = ["status", "parser_version", "error_code"]
    list_select_related = ["document"]


@admin.register(Section)
class SectionAdmin(ReadOnlyAdmin):
    list_display = ["heading", "section_number", "kind", "depth", "position", "ingestion_run"]
    list_filter = ["kind"]
    search_fields = ["heading"]

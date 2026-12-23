from typing import Any

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.core.api.serializers import PROCESSING_RUN_FIELDS, ProcessingRunSerializer
from apps.documents.models import Document, IngestionRun, Section, TextBlock


class DocumentUploadSerializer(serializers.Serializer[None]):
    file = serializers.FileField(allow_empty_file=False)
    title = serializers.CharField(max_length=255, required=False, allow_blank=False)


class IngestionRunSerializer(ProcessingRunSerializer):
    document_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = IngestionRun
        fields = (
            *PROCESSING_RUN_FIELDS,
            "document_id",
            "parser_version",
            "page_count",
            "section_count",
            "word_count",
            "extraction_warnings",
            "extraction_statistics",
        )
        read_only_fields = fields


class DocumentSerializer(serializers.ModelSerializer[Document]):
    latest_ingestion = serializers.SerializerMethodField()

    class Meta:
        model = Document
        fields = (
            "id",
            "title",
            "original_filename",
            "content_type",
            "file_size",
            "checksum",
            "detected_language",
            "latest_ingestion",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    @extend_schema_field(IngestionRunSerializer(allow_null=True))
    def get_latest_ingestion(self, document: Document) -> dict[str, Any] | None:
        # Uses the prefetch from ``selectors.documents_for`` to avoid one query per document.
        runs: list[IngestionRun] | None = getattr(document, "ingestion_runs_newest_first", None)
        if runs is None:
            runs = list(document.ingestion_runs.order_by("-created_at", "-id")[:1])
        return IngestionRunSerializer(runs[0]).data if runs else None


class UploadResultSerializer(serializers.Serializer[None]):
    document = DocumentSerializer()
    ingestion_run = IngestionRunSerializer()


class SectionSerializer(serializers.ModelSerializer[Section]):
    parent_id = serializers.UUIDField(read_only=True, allow_null=True)

    class Meta:
        model = Section
        fields = (
            "id",
            "parent_id",
            "heading",
            "section_number",
            "kind",
            "depth",
            "position",
            "start_page",
            "end_page",
            "word_count",
        )
        read_only_fields = fields


class TextBlockSerializer(serializers.ModelSerializer[TextBlock]):
    class Meta:
        model = TextBlock
        fields = (
            "id",
            "block_type",
            "original_text",
            "normalized_text",
            "page_number",
            "position",
            "source_metadata",
        )
        read_only_fields = fields

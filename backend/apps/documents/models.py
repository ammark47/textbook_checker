import uuid
from pathlib import PurePosixPath

from django.conf import settings
from django.core.files.storage import Storage, storages
from django.db import models

from apps.core.models import ACTIVE_STATUSES, ProcessingRun

DOCUMENT_ROOT = "documents"


def get_document_storage() -> Storage:
    return storages["documents"]


def document_upload_path(instance: Document, filename: str) -> str:
    # Never trust the client filename for storage; it is kept only as metadata.
    extension = PurePosixPath(filename).suffix.lower()[:10]
    return f"{DOCUMENT_ROOT}/{instance.owner_id}/{instance.id}/original{extension}"


class DocumentFormat(models.TextChoices):
    PDF = "application/pdf", "PDF"
    DOCX = (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "DOCX",
    )


class Document(models.Model):
    """An uploaded textbook. The stored original file is never modified after upload."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    # DO_NOTHING keeps the database-level cascade chain below Document uniform (fields.E323).
    # The plain FK constraint still rejects deleting a user who owns documents; documents must
    # be removed through the deletion service so stored files are cleaned up.
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.DO_NOTHING, related_name="documents"
    )
    title = models.CharField(max_length=255)
    original_filename = models.CharField(max_length=255)
    file = models.FileField(
        storage=get_document_storage, upload_to=document_upload_path, max_length=512
    )
    content_type = models.CharField(max_length=128, choices=DocumentFormat.choices)
    file_size = models.PositiveBigIntegerField()
    checksum = models.CharField(max_length=64, help_text="SHA-256 of the original file.")
    detected_language = models.CharField(max_length=16, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["owner", "-created_at"], name="document_owner_created_idx"),
            models.Index(fields=["owner", "checksum"], name="document_owner_checksum_idx"),
        ]

    def __str__(self) -> str:
        return self.title


class IngestionErrorCode(models.TextChoices):
    OCR_REQUIRED = "OCR_REQUIRED", "Scanned or image-only document (OCR required)"
    ENCRYPTED = "ENCRYPTED", "Encrypted document"
    MALFORMED = "MALFORMED", "Malformed document"
    EMPTY = "EMPTY", "No usable text content"
    TOO_MANY_PAGES = "TOO_MANY_PAGES", "Page limit exceeded"
    RESOURCE_LIMIT = "RESOURCE_LIMIT", "Resource limit exceeded"
    CHECKSUM_MISMATCH = "CHECKSUM_MISMATCH", "Stored file does not match its checksum"
    FILE_MISSING = "FILE_MISSING", "Stored file is missing"
    INTERRUPTED = "INTERRUPTED", "Processing was interrupted"
    TRANSIENT = "TRANSIENT", "Transient infrastructure failure"
    INTERNAL = "INTERNAL", "Unexpected internal error"


class IngestionRun(ProcessingRun):
    """One attempt to extract and normalize a document with a specific parser version.

    Successful runs are immutable; re-ingestion always creates a new run.
    """

    document = models.ForeignKey(
        Document, on_delete=models.DB_CASCADE, related_name="ingestion_runs"
    )
    parser_version = models.CharField(max_length=32)
    configuration = models.JSONField(default=dict, blank=True)
    page_count = models.PositiveIntegerField(null=True, blank=True)
    section_count = models.PositiveIntegerField(null=True, blank=True)
    word_count = models.PositiveIntegerField(null=True, blank=True)
    extraction_warnings = models.JSONField(default=list, blank=True)
    extraction_statistics = models.JSONField(default=dict, blank=True)

    class Meta(ProcessingRun.Meta):
        ordering = ["-created_at", "-id"]
        constraints = [
            *ProcessingRun.Meta.constraints,
            models.UniqueConstraint(
                fields=["document", "parser_version"],
                condition=models.Q(status__in=ACTIVE_STATUSES),
                name="ingestion_one_active_per_parser",
            ),
            models.UniqueConstraint(fields=["id", "document"], name="ingestion_id_document_uniq"),
        ]
        indexes = [
            models.Index(
                fields=["document", "status", "-completed_at"], name="ingestion_doc_status_idx"
            ),
            models.Index(fields=["status", "heartbeat_at"], name="ingestion_status_hb_idx"),
        ]

    def __str__(self) -> str:
        return f"Ingestion {self.id} ({self.status})"


class SectionKind(models.TextChoices):
    CHAPTER = "CHAPTER", "Chapter"
    SECTION = "SECTION", "Section"
    FRONT_MATTER = "FRONT_MATTER", "Front matter"
    BACK_MATTER = "BACK_MATTER", "Back matter"
    GLOSSARY = "GLOSSARY", "Glossary"
    SYNTHETIC = "SYNTHETIC", "Synthetic (no structure detected)"


class Section(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    ingestion_run = models.ForeignKey(
        IngestionRun, on_delete=models.DB_CASCADE, related_name="sections"
    )
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.DB_CASCADE, related_name="children"
    )
    heading = models.CharField(max_length=500)
    section_number = models.CharField(max_length=32, blank=True, default="")
    kind = models.CharField(max_length=16, choices=SectionKind.choices)
    depth = models.PositiveSmallIntegerField()
    position = models.PositiveIntegerField(help_text="Zero-based pre-order traversal index.")
    start_page = models.PositiveIntegerField(null=True, blank=True)
    end_page = models.PositiveIntegerField(null=True, blank=True)
    word_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["ingestion_run", "position"]
        constraints = [
            models.UniqueConstraint(
                fields=["ingestion_run", "position"], name="section_run_position_uniq"
            ),
            models.UniqueConstraint(fields=["id", "ingestion_run"], name="section_id_run_uniq"),
            models.CheckConstraint(
                condition=models.Q(end_page__isnull=True)
                | models.Q(start_page__isnull=True)
                | models.Q(end_page__gte=models.F("start_page")),
                name="section_page_range_valid",
            ),
        ]
        indexes = [models.Index(fields=["ingestion_run", "section_number"], name="section_num_idx")]

    def __str__(self) -> str:
        return f"{self.section_number} {self.heading}".strip()


class BlockType(models.TextChoices):
    HEADING = "HEADING", "Heading"
    PARAGRAPH = "PARAGRAPH", "Paragraph"
    LIST_ITEM = "LIST_ITEM", "List item"
    EXERCISE = "EXERCISE", "Exercise"
    EXAMPLE = "EXAMPLE", "Example"
    CAPTION = "CAPTION", "Caption"
    GLOSSARY_ENTRY = "GLOSSARY_ENTRY", "Glossary entry"
    TOC_ENTRY = "TOC_ENTRY", "Table of contents entry"
    BIBLIOGRAPHY = "BIBLIOGRAPHY", "Bibliography entry"
    INDEX_ENTRY = "INDEX_ENTRY", "Index entry"
    PAGE_ARTIFACT = "PAGE_ARTIFACT", "Repeated header, footer, or page number"


class TextBlock(models.Model):
    """An independently addressable passage.

    Analysis offsets refer to ``normalized_text``. ``source_metadata["offset_map"]`` holds
    ``[normalized_start, original_start, length]`` segments mapping back to ``original_text``,
    plus format-specific locators (PDF bounding box, DOCX paragraph index).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    ingestion_run = models.ForeignKey(
        IngestionRun, on_delete=models.DB_CASCADE, related_name="text_blocks"
    )
    section = models.ForeignKey(Section, on_delete=models.DB_CASCADE, related_name="text_blocks")
    block_type = models.CharField(max_length=16, choices=BlockType.choices)
    original_text = models.TextField()
    normalized_text = models.TextField()
    page_number = models.PositiveIntegerField(null=True, blank=True)
    position = models.PositiveIntegerField(help_text="Zero-based document reading order.")
    source_metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["ingestion_run", "position"]
        constraints = [
            models.UniqueConstraint(
                fields=["ingestion_run", "position"], name="textblock_run_position_uniq"
            ),
            models.UniqueConstraint(fields=["id", "ingestion_run"], name="textblock_id_run_uniq"),
        ]
        indexes = [models.Index(fields=["section", "position"], name="textblock_section_pos_idx")]

    def __str__(self) -> str:
        return f"{self.block_type} #{self.position}"

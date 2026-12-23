from apps.core.exceptions import InvalidInput, StateConflict


class DocumentRejected(InvalidInput):
    """The uploaded file failed validation (size, format, or safety checks)."""

    default_code = "document_rejected"


class IngestionNotReady(StateConflict):
    default_code = "ingestion_not_ready"


class StoredFileIntegrityError(Exception):
    """The stored original no longer matches the checksum recorded at upload."""

    code = "CHECKSUM_MISMATCH"

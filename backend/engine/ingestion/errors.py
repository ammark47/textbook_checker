"""Typed ingestion failures.

Each error carries a stable ``code`` that the application layer persists verbatim, so these
values must stay in sync with ``apps.documents.models.IngestionErrorCode``.
"""


class IngestionError(Exception):
    code = "INTERNAL"


class UnsupportedFormatError(IngestionError):
    code = "MALFORMED"


class MalformedDocumentError(IngestionError):
    code = "MALFORMED"


class EncryptedDocumentError(IngestionError):
    code = "ENCRYPTED"


class OcrRequiredError(IngestionError):
    code = "OCR_REQUIRED"


class EmptyDocumentError(IngestionError):
    code = "EMPTY"


class PageLimitExceededError(IngestionError):
    code = "TOO_MANY_PAGES"


class ResourceLimitError(IngestionError):
    code = "RESOURCE_LIMIT"

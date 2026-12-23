"""Application-level errors raised by services.

Services never construct HTTP responses; the API exception handler maps these classes to
status codes so the same services can be used from management commands and tasks.
"""

from typing import Any


class ApplicationError(Exception):
    default_code = "application_error"

    def __init__(
        self, message: str, *, code: str | None = None, details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.details = details or {}


class InvalidInput(ApplicationError):
    default_code = "invalid_input"


class ResourceNotFound(ApplicationError):
    default_code = "not_found"


class StateConflict(ApplicationError):
    default_code = "conflict"


class ServiceUnavailable(ApplicationError):
    """A required local resource (for example the NLP model) is missing or unusable."""

    default_code = "service_unavailable"

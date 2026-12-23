"""Consistent error envelope for every API error response.

Shape: ``{"error": {"code": str, "message": str, "details": object}}``.
"""

from typing import Any

from django.core.exceptions import PermissionDenied
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from apps.core.exceptions import (
    ApplicationError,
    InvalidInput,
    ResourceNotFound,
    ServiceUnavailable,
    StateConflict,
)

_APPLICATION_STATUS: dict[type[ApplicationError], int] = {
    InvalidInput: status.HTTP_400_BAD_REQUEST,
    ResourceNotFound: status.HTTP_404_NOT_FOUND,
    StateConflict: status.HTTP_409_CONFLICT,
    ServiceUnavailable: status.HTTP_503_SERVICE_UNAVAILABLE,
}


def _envelope(code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details or {}}}


def api_exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    if isinstance(exc, ApplicationError):
        http_status = next(
            (code for cls, code in _APPLICATION_STATUS.items() if isinstance(exc, cls)),
            status.HTTP_400_BAD_REQUEST,
        )
        return Response(_envelope(exc.code, exc.message, exc.details), status=http_status)

    if isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, PermissionDenied):
        exc = exceptions.PermissionDenied()

    response = drf_exception_handler(exc, context)
    if response is None or not isinstance(exc, exceptions.APIException):
        return response

    if isinstance(exc, exceptions.ValidationError):
        response.data = _envelope("validation_error", "The request is invalid.", exc.detail)
    else:
        codes = exc.get_codes()
        code = codes if isinstance(codes, str) else "error"
        response.data = _envelope(code, str(exc.detail))
    return response

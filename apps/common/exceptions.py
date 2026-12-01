"""Every API error has the same body: {"code", "detail", "errors"}."""

import logging

from django.db import IntegrityError, OperationalError
from django.db.models import ProtectedError
from django.http import JsonResponse
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

# PostgreSQL error codes that a concurrent request can legitimately cause.
CONFLICTS = {
    "23503": "A related record was removed or is still in use.",
    "23505": "A record with the same unique value already exists.",
}

# The transaction was rolled back only because of other activity, so a retry can succeed.
RETRYABLE = {
    "40001": "serialization failure",
    "40P01": "deadlock",
    "55P03": "lock timeout",
}

logger = logging.getLogger(__name__)


class Conflict(APIException):
    """The request is valid, but not in the current state of the data."""

    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with existing data."
    default_code = "conflict"


class IdempotencyConflict(Conflict):
    default_detail = "This Idempotency-Key was already used for a different request."
    default_code = "idempotency_key_reused"


class RecordInUse(Conflict):
    default_detail = "This record is in use and cannot be deleted."
    default_code = "record_in_use"


class Busy(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "The system is busy. Please retry the request."
    default_code = "busy"


def error_body(code, detail, errors=None):
    return {"code": code, "detail": detail, "errors": errors or {}}


def translate(exc):
    """Turn expected database errors into API errors. Others stay 500: they are bugs."""
    sqlstate = getattr(exc.__cause__, "sqlstate", None)
    if isinstance(exc, ProtectedError):
        return RecordInUse()
    if isinstance(exc, IntegrityError) and sqlstate in CONFLICTS:
        return Conflict(CONFLICTS[sqlstate])
    if isinstance(exc, OperationalError) and sqlstate in RETRYABLE:
        logger.warning("Request aborted by a %s", RETRYABLE[sqlstate])
        return Busy()
    return exc


def exception_handler(exc, context):
    exc = translate(exc)
    response = drf_exception_handler(exc, context)
    if response is None:
        return None

    data = response.data
    if isinstance(exc, ValidationError):
        errors = data if isinstance(data, dict) else {"non_field_errors": data}
        response.data = error_body("validation_error", "The request is invalid.", errors)
    else:
        detail = data["detail"]
        code = data.get("code") or getattr(detail, "code", "error")
        response.data = error_body(str(code), str(detail))
    if isinstance(exc, Busy):
        response["Retry-After"] = "1"
    return response


def api_error_view(status_code, code, detail, fallback):
    """JSON for errors raised outside DRF; other pages keep Django's default."""
    def view(request, *args, **kwargs):
        if request.path.startswith("/api/"):
            return JsonResponse(error_body(code, detail), status=status_code)
        return fallback(request, *args, **kwargs)

    return view

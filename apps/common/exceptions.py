from django.db import IntegrityError
from django.db.models import ProtectedError
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler
from rest_framework.views import set_rollback

# PostgreSQL error codes that a concurrent request can legitimately cause.
CONFLICTS = {
    "23503": "A related record was removed or is still in use.",
    "23505": "A record with the same unique value already exists.",
}


def exception_handler(exc, context):
    """Return 409 for data conflicts. Other database errors stay 500: they are bugs."""
    message = None
    if isinstance(exc, ProtectedError):
        message = "This record is in use and cannot be deleted."
    elif isinstance(exc, IntegrityError):
        message = CONFLICTS.get(getattr(exc.__cause__, "sqlstate", None))
    if message is None:
        return drf_exception_handler(exc, context)
    set_rollback()
    return Response({"detail": message}, status=status.HTTP_409_CONFLICT)


class Conflict(APIException):
    """The request is valid, but not in the current state of the data."""

    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with existing data."
    default_code = "conflict"

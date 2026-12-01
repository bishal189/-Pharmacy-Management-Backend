import logging

from django.db import IntegrityError, OperationalError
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


# The transaction was rolled back only because of other activity, so a retry can succeed.
RETRYABLE = {
    "40001": "serialization failure",
    "40P01": "deadlock",
    "55P03": "lock timeout",
}

logger = logging.getLogger(__name__)


def exception_handler(exc, context):
    """Return 409 for data conflicts and 503 for lock problems.

    Other database errors stay 500: they are bugs.
    """
    if isinstance(exc, OperationalError):
        reason = RETRYABLE.get(getattr(exc.__cause__, "sqlstate", None))
        if reason:
            logger.warning("Request aborted by a %s", reason)
            set_rollback()
            return Response(
                {"detail": "The system is busy. Please retry the request."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
                headers={"Retry-After": "1"},
            )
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

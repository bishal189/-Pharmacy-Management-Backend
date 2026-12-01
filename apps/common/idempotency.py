import hashlib
import json
import re

from django.db import connection
from drf_spectacular.utils import OpenApiParameter
from rest_framework.exceptions import ValidationError

KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{8,64}")

IDEMPOTENCY_HEADER = OpenApiParameter(
    "Idempotency-Key",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="Unique value per operation, such as a UUID. Retrying with the same "
    "key and body returns the original result; a different body returns 409.",
)


def get_idempotency_key(request):
    key = request.headers.get("Idempotency-Key", "")
    if not KEY_PATTERN.fullmatch(key):
        raise ValidationError(
            {"Idempotency-Key": ["Send 8-64 letters, digits, hyphens, or underscores."]}
        )
    return key


def hash_request(operation, data):
    payload = json.dumps([operation, data], sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def lock_key(user, key):
    """Make concurrent requests with the same key wait until this transaction ends."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"{user.pk}:{key}"]
        )

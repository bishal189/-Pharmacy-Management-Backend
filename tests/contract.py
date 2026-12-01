"""Checks a response against the OpenAPI schema and the shared error format."""

import json
import re
from functools import cache

from drf_spectacular.generators import SchemaGenerator

# Any endpoint can return these, so they are not listed per operation.
GENERIC = {405, 406, 415, 500}


@cache
def schema():
    return SchemaGenerator().get_schema(request=None, public=True)


@cache
def operations():
    """[(method, path regex, documented status codes)], fixed paths before {id} ones."""
    found = []
    for path, methods in sorted(schema()["paths"].items(), key=lambda p: "{" in p[0]):
        regex = re.compile(re.sub(r"\{[^}]+\}", "[^/]+", path) + r"\Z")
        for method, operation in methods.items():
            found.append((method.upper(), regex, {int(c) for c in operation["responses"]}))
    return found


def check_contract(method, path, response):
    if not path.startswith("/api/v1/"):
        return
    status = response.status_code
    if status >= 400:
        assert response["Content-Type"] == "application/json"
        body = json.loads(response.content)
        assert set(body) == {"code", "detail", "errors"}, body
        assert re.fullmatch(r"[a-z_]+", body["code"]), body
        assert isinstance(body["detail"], str) and body["detail"], body
        assert isinstance(body["errors"], dict), body
        assert bool(body["errors"]) == (body["code"] == "validation_error"), body
    for documented_method, regex, codes in operations():
        if documented_method == method and regex.match(path):
            assert status in codes | GENERIC, f"{method} {path}: undocumented {status}"
            return
    # Not in the schema: an unknown URL or an unsupported method.
    assert status in {401, 403, 404, 405} or method == "OPTIONS", (method, path, status)

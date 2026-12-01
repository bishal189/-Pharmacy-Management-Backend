"""Adds the shared error responses to the OpenAPI schema."""

EXAMPLES = {
    "400": (
        "Invalid input",
        {
            "code": "validation_error",
            "detail": "The request is invalid.",
            "errors": {"name": ["This field is required."]},
        },
    ),
    "401": (
        "Missing or invalid credentials",
        {
            "code": "not_authenticated",
            "detail": "Authentication credentials were not provided.",
            "errors": {},
        },
    ),
    "403": (
        "Not allowed for this role, or the branch is inactive",
        {
            "code": "permission_denied",
            "detail": "You do not have permission to perform this action.",
            "errors": {},
        },
    ),
    "404": (
        "Not found, or belongs to another branch",
        {"code": "not_found", "detail": "Not found.", "errors": {}},
    ),
    "409": (
        "Conflicts with existing data",
        {
            "code": "conflict",
            "detail": "A record with the same unique value already exists.",
            "errors": {},
        },
    ),
    "429": (
        "Too many attempts",
        {
            "code": "throttled",
            "detail": "Request was throttled. Expected available in 60 seconds.",
            "errors": {},
        },
    ),
    "503": (
        "Database busy; safe to retry with the same Idempotency-Key",
        {
            "code": "busy",
            "detail": "The system is busy. Please retry the request.",
            "errors": {},
        },
    ),
}

STOCK_CONFLICTS = {
    "insufficient_stock": "Not enough stock: Syrup (requested 11, available 10).",
    "idempotency_key_reused": (
        "This Idempotency-Key was already used for a different request."
    ),
}

ERROR_SCHEMA = {
    "type": "object",
    "description": "Body of every error response.",
    "properties": {
        "code": {"type": "string", "description": "Stable, machine-readable code."},
        "detail": {"type": "string", "description": "Human-readable message."},
        "errors": {
            "type": "object",
            "additionalProperties": {},
            "description": "Messages per field; only filled for validation errors.",
        },
    },
    "required": ["code", "detail", "errors"],
}


def error_codes(path, method, operation):
    parameters = operation.get("parameters", [])
    in_query = any(p["in"] == "query" for p in parameters)
    writes = method != "get"
    if path.startswith("/api/v1/auth/"):
        codes = {"401"}
        if "requestBody" in operation:
            codes.add("400")
        if path.endswith("/login/"):
            codes.add("429")
        return codes
    codes = {"401", "403"}
    if "requestBody" in operation or in_query or method == "delete":
        codes.add("400")
    if "{" in path or any(p["name"] == "page" for p in parameters):
        codes.add("404")
    if writes:
        codes |= {"409", "503"}
    return codes


def add_error_responses(result, generator, request, public):
    result["components"].setdefault("schemas", {})["Error"] = ERROR_SCHEMA
    for path, operations in result["paths"].items():
        for method, operation in operations.items():
            idempotent = any(
                p["name"] == "Idempotency-Key" for p in operation.get("parameters", [])
            )
            for code in sorted(error_codes(path, method, operation)):
                description, example = EXAMPLES[code]
                content = {"schema": {"$ref": "#/components/schemas/Error"}}
                if code == "409" and idempotent:
                    content["examples"] = {
                        name: {"value": {"code": name, "detail": detail, "errors": {}}}
                        for name, detail in STOCK_CONFLICTS.items()
                    }
                else:
                    content["example"] = example
                operation["responses"][code] = {
                    "description": description,
                    "content": {"application/json": content},
                }
    return result

import json

import pytest
from django.db import DatabaseError

from apps.accounts.models import Role
from tests.contract import operations, schema
from tests.helpers import send

PUBLIC = {"/api/v1/auth/login/", "/api/v1/auth/refresh/", "/api/v1/auth/logout/"}
OPERATIONS = [
    (method, path) for path, methods in schema()["paths"].items() for method in methods
]
MEDICINES = "/api/v1/medicines/"


@pytest.fixture
def manager(client_for, branch_admin):
    return client_for(branch_admin)


def body_of(response):
    return json.loads(response.content)


# --- Whole API ---


def test_schema_covers_every_feature():
    tags = {o["tags"][0] for m in schema()["paths"].values() for o in m.values()}
    assert tags == {
        "auth", "users", "branches", "categories", "medicines",
        "batches", "inventory", "stock-movements", "invoices",
    }  # fmt: skip
    assert len(operations()) == len(OPERATIONS) > 30


@pytest.mark.parametrize("method,path", OPERATIONS)
def test_every_endpoint_requires_login(api, db, method, path):
    """Generated from the schema, so new endpoints are covered automatically."""
    if path in PUBLIC:
        pytest.skip("public by design")
    url = path.replace("{id}", "1")
    response = getattr(api, method)(url, {}, **({} if method == "get" else {"format": "json"}))
    assert response.status_code == 401
    assert body_of(response)["code"] == "not_authenticated"


@pytest.mark.parametrize("method,path", OPERATIONS)
def test_every_endpoint_is_documented(method, path):
    operation = schema()["paths"][path][method]
    assert operation.get("description"), "missing description"
    if path in PUBLIC:
        assert not any(operation.get("security", []))
    else:
        assert {"jwtAuth": []} in operation["security"]
    for code, response in operation["responses"].items():
        if int(code) >= 400:
            content = response["content"]["application/json"]
            assert content["schema"] == {"$ref": "#/components/schemas/Error"}
            assert "example" in content or "examples" in content


@pytest.mark.parametrize("method,path", OPERATIONS)
def test_request_bodies_have_examples(method, path):
    content = schema()["paths"][path][method].get("requestBody", {}).get("content", {})
    if path.endswith(("refresh/", "logout/", "change-password/")):
        pytest.skip("simple body")
    assert all("examples" in c for c in content.values())
    assert set(content) <= {"application/json"}


# The examples shown in Swagger must really work, so send them.
def example(path):
    content = schema()["paths"][path]["post"]["requestBody"]["content"]["application/json"]
    return next(iter(content["examples"].values()))["value"]


def test_swagger_examples_work_in_order(client_for, super_admin, manager, branch):
    root = client_for(super_admin)
    assert root.post("/api/v1/branches/", example("/api/v1/branches/")).status_code == 201
    user = {**example("/api/v1/users/"), "branch": branch.pk}
    assert root.post("/api/v1/users/", user).status_code == 201

    category = manager.post("/api/v1/categories/", example("/api/v1/categories/")).data
    body = {**example("/api/v1/medicines/"), "category": category["id"]}
    medicines = [
        manager.post(MEDICINES, {**body, "name": name}).data["id"] for name in "AB"
    ]
    for pk in medicines:
        path = "/api/v1/inventory/stock-in/"
        response = send(manager, path, {**example(path), "medicine": pk})
        assert response.status_code == 201, response.data
    adjust = "/api/v1/batches/{id}/adjust/"
    url = adjust.format(id=response.data["batch"])
    assert send(manager, url, example(adjust)).status_code == 201
    sale = example("/api/v1/invoices/")
    sale["items"] = [
        {**item, "medicine": pk}
        for item, pk in zip(sale["items"], medicines, strict=True)
    ]
    assert send(manager, "/api/v1/invoices/", sale).status_code == 201


# --- Error format ---


def test_validation_error(manager):
    response = manager.post(MEDICINES, {})
    assert response.status_code == 400
    body = body_of(response)
    assert body["code"] == "validation_error"
    assert set(body["errors"]) == {"name", "category", "price"}
    assert body["errors"]["name"] == ["This field is required."]


def test_errors_without_a_field(client_for, super_admin):
    response = client_for(super_admin).delete(f"/api/v1/users/{super_admin.pk}/")
    assert response.status_code == 400
    assert body_of(response)["errors"] == {
        "non_field_errors": ["You cannot deactivate your own account."]
    }


def test_error_codes(api, manager, client_for, staff, medicine, category, make_batch):
    batch = make_batch(1)
    adjust = f"/api/v1/batches/{batch.pk}/adjust/"
    cashier = client_for(staff)
    login = {"username": "x", "password": "y"}
    bad_token = {"HTTP_AUTHORIZATION": "Bearer junk"}
    shortage = {"change": -5, "reason": "x"}
    key = "reused-key-1"
    assert send(manager, adjust, {"change": 1, "reason": "x"}, key).status_code == 201
    cases = [
        (api.get(MEDICINES), 401, "not_authenticated"),
        (api.get(MEDICINES, **bad_token), 401, "token_not_valid"),
        (api.post("/api/v1/auth/login/", login), 401, "no_active_account"),
        (api.post("/api/v1/auth/refresh/", {"refresh": "x"}), 401, "token_not_valid"),
        (cashier.post(MEDICINES, {}), 403, "permission_denied"),
        (manager.get(f"{MEDICINES}999999/"), 404, "not_found"),
        (manager.get(MEDICINES, {"page": 99}), 404, "not_found"),
        (manager.put("/api/v1/invoices/", {}), 405, "method_not_allowed"),
        (manager.delete(f"/api/v1/categories/{category.pk}/"), 409, "record_in_use"),
        (send(manager, adjust, shortage), 409, "insufficient_stock"),
        (send(manager, adjust, shortage, key), 409, "idempotency_key_reused"),
        (
            manager.post(MEDICINES, "<a/>", content_type="text/xml"),
            415,
            "unsupported_media_type",
        ),
    ]
    for response, status, code in cases:
        body = body_of(response)
        assert (response.status_code, body["code"]) == (status, code), body


def test_throttled(api, db):
    for _ in range(11):
        response = api.post("/api/v1/auth/login/", {"username": "x", "password": "y"})
    assert response.status_code == 429
    assert body_of(response)["code"] == "throttled" and "Retry-After" in response


@pytest.mark.parametrize(
    "raw", [b"{", b"\xff\xfe", b"[" * 100_000, b'{"a":' * 50_000, b"1" * 5000, b'{"a": NaN}']
)
def test_malformed_json_is_400(manager, raw):
    response = manager.generic("POST", MEDICINES, raw, content_type="application/json")
    assert response.status_code == 400
    assert body_of(response)["code"] in {"parse_error", "validation_error"}


@pytest.mark.parametrize("method", ["get", "post", "put", "patch", "delete"])
@pytest.mark.parametrize("path", ["/api/v1/nope/", "/api/v1/medicines", "/api/", "/api/v2/x"])
@pytest.mark.parametrize("debug", [True, False])
def test_unknown_urls_are_json_404(api, db, settings, method, path, debug):
    settings.DEBUG = debug
    response = getattr(api, method)(path)
    assert response.status_code == 404
    assert body_of(response)["code"] == "not_found"


def test_unexpected_errors_hide_details(manager, monkeypatch):
    def fail(*args, **kwargs):
        raise DatabaseError("secret table name")

    monkeypatch.setattr("apps.medicines.views.with_stock", fail)
    manager.raise_request_exception = False
    response = manager.get(MEDICINES)
    assert response.status_code == 500
    assert body_of(response)["code"] == "server_error"
    assert b"secret" not in response.content


def test_pages_outside_the_api_keep_html_errors(client, db):
    response = client.get("/nope/")
    assert response.status_code == 404
    assert response["Content-Type"].startswith("text/html")


def test_json_even_for_browsers(manager):
    response = manager.get(MEDICINES, HTTP_ACCEPT="text/html,*/*;q=0.8")
    assert response["Content-Type"] == "application/json"


def test_roles_are_documented():
    roles = schema()["components"]["schemas"]["RoleEnum"]["enum"]
    assert set(roles) == set(Role.values)


@pytest.mark.parametrize(
    "path,text",
    [
        ("/api/v1/invoices/", "deduct its stock"),
        ("/api/v1/inventory/stock-in/", "Receive stock"),
        ("/api/v1/batches/{id}/adjust/", "Correct the quantity"),
    ],
)
def test_stock_operations_have_their_own_description(path, text):
    assert text in schema()["paths"][path]["post"]["description"]

"""The Django admin site must not bypass the rules of the API."""

import pytest
from django.contrib import admin

from apps.accounts.models import User
from apps.billing.models import Invoice
from apps.branches.models import Branch
from apps.inventory.models import Batch, StockMovement
from tests.conftest import PASSWORD
from tests.helpers import day, send


@pytest.fixture
def site(client, db):
    User.objects.create_superuser("boss", password=PASSWORD)
    assert client.login(username="boss", password=PASSWORD)
    return client


@pytest.fixture
def sale(client_for, branch_admin, medicine):
    api = client_for(branch_admin)
    body = {
        "medicine": medicine.pk, "batch_number": "A", "quantity": 10,
        "expiry_date": day(30), "cost_price": "1",
    }  # fmt: skip
    assert send(api, "/api/v1/inventory/stock-in/", body).status_code == 201
    body = {"items": [{"medicine": medicine.pk, "quantity": 1}]}
    assert send(api, "/api/v1/invoices/", body).status_code == 201


@pytest.mark.parametrize("model", [Batch, StockMovement, Invoice])
def test_stock_and_invoices_are_view_only(site, sale, model):
    base = f"/admin/{model._meta.app_label}/{model._meta.model_name}/"
    record = f"{base}{model.objects.first().pk}/"
    assert site.get(base).status_code == 200
    assert site.get(f"{record}change/").status_code == 200
    assert site.post(f"{base}add/", {}).status_code == 403
    assert site.post(f"{record}change/", {"quantity": 999}).status_code == 403
    assert site.post(f"{record}delete/", {"post": "yes"}).status_code == 403


def test_every_admin_page_opens(site, sale):
    for model in admin.site._registry:
        if not model.__module__.startswith("apps."):
            continue
        base = f"/admin/{model._meta.app_label}/{model._meta.model_name}/"
        assert site.get(base).status_code == 200, base
        assert site.get(f"{base}add/").status_code in (200, 403), base


@pytest.mark.parametrize("fixture", ["branch_admin", "staff"])
def test_other_roles_cannot_open_the_admin_site(request, client, fixture):
    client.force_login(request.getfixturevalue(fixture))
    response = client.get("/admin/inventory/batch/")
    assert response.status_code == 302 and "login" in response["Location"]


def test_branch_in_use_cannot_be_deleted(site, sale, branch):
    site.post(f"/admin/branches/branch/{branch.pk}/delete/", {"post": "yes"})
    assert Branch.objects.filter(pk=branch.pk).exists()


def test_adding_staff_without_a_branch_shows_an_error(site):
    body = {
        "username": "new", "password1": PASSWORD, "password2": PASSWORD,
        "usable_password": "true", "role": "STAFF", "branch": "",
    }  # fmt: skip
    response = site.post("/admin/accounts/user/add/", body)
    assert response.status_code == 200
    assert b"need a branch" in response.content
    assert not User.objects.filter(username="new").exists()

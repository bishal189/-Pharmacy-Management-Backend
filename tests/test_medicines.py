import threading
from datetime import date, datetime, timedelta, timezone as tz
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError
from django.utils import timezone

from apps.inventory.models import Batch
from apps.medicines.models import Category, Medicine

URL = "/api/v1/medicines/"
CATEGORIES = "/api/v1/categories/"
BATCHES = "/api/v1/batches/"
USERS = "/api/v1/users/"


def url(obj, base=URL):
    return f"{base}{obj.pk}/"


def names(response):
    assert response.status_code == 200, response.data
    return [row["name"] for row in response.data["results"]]


def days(n):
    return timezone.localdate() + timedelta(days=n)


@pytest.fixture
def root(client_for, super_admin):
    return client_for(super_admin)


@pytest.fixture
def manager(client_for, branch_admin):
    return client_for(branch_admin)


@pytest.fixture
def cashier(client_for, staff):
    return client_for(staff)


@pytest.fixture
def body(category):
    return {"name": "Ibuprofen 400mg", "category": category.pk, "price": "5.75"}


# --- Catalog CRUD and permissions ---


@pytest.mark.parametrize("fixture", ["root", "manager"])
def test_admins_manage_medicines(request, fixture, body):
    client = request.getfixturevalue(fixture)
    created = client.post(URL, body)
    assert created.status_code == 201
    assert created.data["price"] == "5.75"
    assert created.data["category_name"] == "Painkillers"
    assert (created.data["quantity"], created.data["expiry_date"]) == (0, None)

    medicine = Medicine.objects.get(pk=created.data["id"])
    assert client.get(url(medicine)).status_code == 200
    assert client.put(url(medicine), {**body, "price": "6.00"}).status_code == 200
    assert client.patch(url(medicine), {"description": "With food"}).status_code == 200
    medicine.refresh_from_db()
    assert (medicine.price, medicine.description) == (Decimal("6.00"), "With food")
    assert client.delete(url(medicine)).status_code == 204


@pytest.mark.parametrize("base", [URL, CATEGORIES])
def test_staff_can_only_read(cashier, medicine, category, body, base):
    obj = medicine if base == URL else category
    assert cashier.get(base).status_code == 200
    assert cashier.get(url(obj, base)).status_code == 200
    assert cashier.post(base, body).status_code == 403
    assert cashier.put(url(obj, base), body).status_code == 403
    assert cashier.patch(url(obj, base), {"name": "X"}).status_code == 403
    assert cashier.delete(url(obj, base)).status_code == 403


@pytest.mark.parametrize("base", [URL, CATEGORIES, BATCHES])
def test_anonymous_gets_401(api, db, base):
    assert api.get(base).status_code == 401
    assert api.post(base, {}).status_code == 401


@pytest.mark.parametrize(
    "overrides,field",
    [
        ({"name": ""}, "name"),
        ({"name": "   "}, "name"),
        ({"name": "paracetamol 500MG"}, "name"),
        ({"name": "x" * 201}, "name"),
        ({"price": "-0.01"}, "price"),
        ({"price": "1.005"}, "price"),
        ({"price": "123456789.00"}, "price"),
        ({"price": "NaN"}, "price"),
        ({"price": "free"}, "price"),
        ({"category": 999999}, "category"),
        ({"category": ""}, "category"),
    ],
)
def test_medicine_validation(manager, medicine, body, overrides, field):
    response = manager.post(URL, {**body, **overrides})
    assert response.status_code == 400
    assert field in response.data["errors"]


@pytest.mark.parametrize("field", ["name", "category", "price"])
def test_required_fields(manager, body, field):
    del body[field]
    response = manager.post(URL, body)
    assert response.status_code == 400 and field in response.data["errors"]


def test_stock_fields_cannot_be_set_through_the_catalog(manager, medicine, make_batch):
    batch = make_batch(10)
    response = manager.patch(
        url(medicine), {"quantity": 999, "expiry_date": "2099-01-01"}
    )
    assert response.status_code == 200 and response.data["quantity"] == 10
    batch.refresh_from_db()
    assert batch.quantity == 10


def test_rename_keeping_same_name_is_allowed(manager, medicine):
    response = manager.patch(url(medicine), {"name": "PARACETAMOL 500mg"})
    assert response.status_code == 200


def test_unknown_medicine_is_404(manager):
    assert manager.get(f"{URL}999999/").status_code == 404


# --- Deactivation ---


def test_delete_deactivates_and_keeps_batches(manager, cashier, medicine, make_batch):
    batch = make_batch()
    assert manager.delete(url(medicine)).status_code == 204
    medicine.refresh_from_db()
    assert not medicine.is_active
    assert Batch.objects.filter(pk=batch.pk).exists()

    assert names(manager.get(URL)) == []
    assert names(manager.get(URL, {"is_active": "false"})) == [medicine.name]
    assert manager.get(url(medicine)).status_code == 200
    # Staff never see inactive medicines.
    assert names(cashier.get(URL, {"is_active": "false"})) == []
    assert cashier.get(url(medicine)).status_code == 404

    assert manager.patch(url(medicine), {"is_active": True}).status_code == 200
    assert names(cashier.get(URL)) == [medicine.name]


# --- Categories ---


def test_category_crud(manager):
    created = manager.post(CATEGORIES, {"name": "Vitamins"})
    assert created.status_code == 201
    category = Category.objects.get(pk=created.data["id"])
    assert manager.patch(url(category, CATEGORIES), {"name": "Vits"}).status_code == 200
    assert manager.delete(url(category, CATEGORIES)).status_code == 204
    assert not Category.objects.filter(pk=category.pk).exists()


@pytest.mark.parametrize("name", ["", "PAINKILLERS", "x" * 101])
def test_category_validation(manager, category, name):
    response = manager.post(CATEGORIES, {"name": name})
    assert response.status_code == 400 and "name" in response.data["errors"]


def test_category_in_use_returns_409(manager, medicine, category):
    response = manager.delete(url(category, CATEGORIES))
    assert response.status_code == 409 and "detail" in response.data
    assert Category.objects.filter(pk=category.pk).exists()


# --- Stock figures ---


def test_stock_figures_ignore_expired_and_empty_batches(manager, medicine, make_batch):
    make_batch(10, days=60)
    make_batch(5, days=20)
    make_batch(0, days=1)
    make_batch(7, days=-1)
    data = manager.get(url(medicine)).data
    assert data["quantity"] == 15
    assert data["expired_quantity"] == 7
    assert data["expiry_date"] == days(20).isoformat()


def test_batch_is_valid_through_its_expiry_date(manager, medicine, make_batch):
    make_batch(3, days=0)
    data = manager.get(url(medicine)).data
    assert (data["quantity"], data["expired_quantity"]) == (3, 0)


def test_today_follows_the_configured_time_zone(
    manager, medicine, make_batch, settings, monkeypatch
):
    # 20:00 UTC on the 1st is already the 2nd in Kathmandu.
    settings.TIME_ZONE = "Asia/Kathmandu"
    moment = datetime(2030, 1, 1, 20, tzinfo=tz.utc)
    make_batch(4, expiry_date=date(2030, 1, 1))
    batch = Batch.objects.get()
    assert timezone.localdate(moment) == date(2030, 1, 2)
    monkeypatch.setattr(timezone, "localdate", lambda: date(2030, 1, 2))
    from apps.medicines.views import MedicineViewSet
    from types import SimpleNamespace

    view = MedicineViewSet(action="retrieve")
    view.request = SimpleNamespace(
        user=SimpleNamespace(
            is_authenticated=True, is_super_admin=True, role="SUPER_ADMIN"
        ),
        query_params={},
    )
    row = view.get_queryset().get(pk=batch.medicine_id)
    assert (row.quantity, row.expired_quantity) == (0, 4)


def test_stock_figures_are_per_branch(root, manager, medicine, make_batch, branch, other_branch):
    make_batch(10)
    make_batch(100, branch=other_branch)
    assert manager.get(url(medicine)).data["quantity"] == 10
    assert root.get(url(medicine)).data["quantity"] == 110
    for target, expected in ((branch, 10), (other_branch, 100)):
        response = root.get(url(medicine), {"branch": target.pk})
        assert response.data["quantity"] == expected


def test_branch_parameter_cannot_reach_other_branches(manager, medicine, branch, other_branch):
    assert manager.get(URL, {"branch": branch.pk}).status_code == 200
    foreign = manager.get(URL, {"branch": other_branch.pk})
    missing = manager.get(URL, {"branch": 999999})
    assert foreign.status_code == missing.status_code == 400
    assert foreign.data == missing.data


@pytest.mark.parametrize("value", ["abc", "-1", "²", "9" * 40, "1.5"])
def test_invalid_branch_parameter_is_400(root, medicine, value):
    assert root.get(URL, {"branch": value}).status_code == 400


# --- Search, filters, pagination ---


@pytest.fixture
def catalog(category, medicine, make_batch):
    other = Category.objects.create(name="Antibiotics")
    for name, price in (("Amoxicillin", "12.00"), ("Azithromycin", "20.00")):
        Medicine.objects.create(name=name, category=other, price=price)
    make_batch(5)
    return other


@pytest.mark.parametrize(
    "params,expected",
    [
        ({}, ["Amoxicillin", "Azithromycin", "Paracetamol 500mg"]),
        ({"search": "para"}, ["Paracetamol 500mg"]),
        ({"search": "antibio"}, ["Amoxicillin", "Azithromycin"]),
        ({"price_min": "12", "price_max": "15"}, ["Amoxicillin"]),
        ({"in_stock": "true"}, ["Paracetamol 500mg"]),
        ({"in_stock": "false"}, ["Amoxicillin", "Azithromycin"]),
        ({"ordering": "-price"}, ["Azithromycin", "Amoxicillin", "Paracetamol 500mg"]),
    ],
)
def test_search_filter_and_order(cashier, catalog, params, expected):
    assert names(cashier.get(URL, params)) == expected


def test_filter_by_category(cashier, catalog):
    result = names(cashier.get(URL, {"category": catalog.pk}))
    assert result == ["Amoxicillin", "Azithromycin"]


def test_pagination(cashier, category):
    Medicine.objects.bulk_create(
        Medicine(name=f"M{i:02}", category=category, price=1) for i in range(25)
    )
    first = cashier.get(URL)
    assert first.data["count"] == 25 and len(first.data["results"]) == 20
    assert len(cashier.get(URL, {"page": 2}).data["results"]) == 5
    assert cashier.get(URL, {"page": 3}).status_code == 404


def test_list_query_count_is_constant(cashier, category, django_assert_max_num_queries):
    Medicine.objects.bulk_create(
        Medicine(name=f"M{i}", category=category, price=1) for i in range(15)
    )
    # Authentication, branch, count, and page.
    with django_assert_max_num_queries(4):
        cashier.get(URL)


# --- Batches ---


def test_batches_are_scoped_and_ordered_by_expiry(manager, root, make_batch, other_branch):
    late, soon = make_batch(days=90), make_batch(days=5)
    foreign = make_batch(branch=other_branch)
    rows = manager.get(BATCHES).data["results"]
    assert [r["id"] for r in rows] == [soon.pk, late.pk]
    assert manager.get(url(foreign, BATCHES)).status_code == 404
    assert root.get(url(foreign, BATCHES)).status_code == 200
    assert root.get(BATCHES).data["count"] == 3


def test_batch_filters(manager, make_batch):
    old = make_batch(days=-1)
    make_batch()
    rows = manager.get(BATCHES, {"expired": "true"}).data["results"]
    assert [r["id"] for r in rows] == [old.pk] and rows[0]["is_expired"] is True
    assert manager.get(BATCHES, {"medicine": old.medicine_id}).data["count"] == 2


@pytest.mark.parametrize("base", [BATCHES, USERS])
def test_branch_filter_does_not_reveal_branches(manager, make_batch, other_branch, base):
    make_batch(branch=other_branch)
    foreign = manager.get(base, {"branch": other_branch.pk})
    missing = manager.get(base, {"branch": 999999})
    assert foreign.status_code == missing.status_code == 200
    assert foreign.data == missing.data and foreign.data["count"] == 0


@pytest.mark.parametrize("fixture", ["root", "manager", "cashier"])
def test_batches_are_read_only(request, make_batch, fixture):
    client, batch = request.getfixturevalue(fixture), make_batch(10)
    assert client.post(BATCHES, {}).status_code == 405
    assert client.patch(url(batch, BATCHES), {"quantity": 99}).status_code == 405
    assert client.delete(url(batch, BATCHES)).status_code == 405
    batch.refresh_from_db()
    assert batch.quantity == 10


# --- Database rules ---


@pytest.mark.parametrize("change", [{"price": -1}, {"name": ""}])
def test_database_enforces_medicine_rules(medicine, change):
    with pytest.raises(IntegrityError), transaction.atomic():
        Medicine.objects.filter(pk=medicine.pk).update(**change)


@pytest.mark.parametrize("change", [{"quantity": -1}, {"cost_price": -1}, {"batch_number": ""}])
def test_database_enforces_batch_rules(make_batch, change):
    batch = make_batch()
    with pytest.raises(IntegrityError), transaction.atomic():
        Batch.objects.filter(pk=batch.pk).update(**change)


def test_database_enforces_unique_names(medicine, category):
    for model, kwargs in (
        (Medicine, {"name": "PARACETAMOL 500MG", "category": category, "price": 1}),
        (Category, {"name": "painKILLERS"}),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            model.objects.create(**kwargs)


def test_batch_number_is_unique_per_branch_and_medicine(make_batch, other_branch):
    make_batch(batch_number="A1")
    make_batch(batch_number="A1", branch=other_branch)
    with pytest.raises(IntegrityError), transaction.atomic():
        make_batch(batch_number="a1")


def test_records_in_use_cannot_be_hard_deleted(medicine, category, branch, make_batch):
    make_batch()
    for obj in (medicine, category, branch):
        with pytest.raises(ProtectedError):
            obj.delete()


# --- Concurrency ---


def in_thread(func):
    results = []

    def run():
        try:
            results.append(func())
        finally:
            connection.close()

    thread = threading.Thread(target=run)
    return thread, results


@pytest.mark.django_db(transaction=True)
def test_concurrent_duplicate_name_returns_409(manager, body, category):
    thread, results = in_thread(lambda: manager.post(URL, body).status_code)
    with transaction.atomic():
        Medicine.objects.create(name=body["name"], category=category, price=1)
        thread.start()
        thread.join(timeout=1.5)
        assert thread.is_alive(), "the insert should wait for the other transaction"
    thread.join(timeout=20)
    assert results == [409]
    assert Medicine.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_category_deleted_during_create_returns_409(manager, body, category):
    thread, results = in_thread(lambda: manager.post(URL, body).status_code)
    with transaction.atomic():
        Category.objects.filter(pk=category.pk).delete()
        thread.start()
        thread.join(timeout=1.5)
        assert thread.is_alive()
    thread.join(timeout=20)
    assert results == [409]
    assert Medicine.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_concurrent_edits_do_not_overwrite_each_other(manager, medicine):
    thread, results = in_thread(
        lambda: manager.patch(url(medicine), {"description": "New"}).status_code
    )
    with transaction.atomic():
        Medicine.objects.filter(pk=medicine.pk).update(price="9.99")
        thread.start()
        thread.join(timeout=1.5)
        assert thread.is_alive()
    thread.join(timeout=20)
    medicine.refresh_from_db()
    assert results == [200]
    assert (medicine.price, medicine.description) == (Decimal("9.99"), "New")

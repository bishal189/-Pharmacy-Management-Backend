import threading
from datetime import timedelta
from uuid import uuid4

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.inventory import services
from apps.inventory.models import Batch, StockMovement
from apps.medicines.models import Medicine

STOCK_IN = "/api/v1/inventory/stock-in/"
LOW = "/api/v1/inventory/low-stock/"
EXPIRING = "/api/v1/inventory/expiring-soon/"
MOVEMENTS = "/api/v1/stock-movements/"
BATCHES = "/api/v1/batches/"


def day(n):
    return (timezone.localdate() + timedelta(days=n)).isoformat()


def send(client, url, body, key=None):
    return client.post(
        url, body, format="json", HTTP_IDEMPOTENCY_KEY=key or str(uuid4())
    )


def adjust(client, batch, change, reason="Stock count", key=None):
    return send(
        client, f"{BATCHES}{batch.pk}/adjust/", {"change": change, "reason": reason}, key
    )


def quantity(batch):
    return Batch.objects.get(pk=batch.pk).quantity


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
def body(medicine):
    return {
        "medicine": medicine.pk,
        "batch_number": "A1",
        "quantity": 20,
        "expiry_date": day(90),
        "cost_price": "1.50",
    }


@pytest.fixture
def stocked(manager, body):
    """A batch of 20 whose stock came through the API."""
    response = send(manager, STOCK_IN, body)
    assert response.status_code == 201, response.data
    return Batch.objects.get(pk=response.data["batch"])


def assert_ledger_matches():
    for batch in Batch.objects.all():
        assert batch.quantity == batch.movements.aggregate(s=Sum("change"))["s"]
        assert batch.quantity == batch.movements.first().balance_after


# --- Stock in ---


def test_stock_in_creates_batch_and_movement(manager, branch_admin, branch, body):
    response = send(manager, STOCK_IN, {**body, "reason": "Delivery 7"})
    assert response.status_code == 201
    batch = Batch.objects.get()
    assert (batch.branch, batch.quantity) == (branch, 20)
    movement = StockMovement.objects.get()
    assert (movement.type, movement.change, movement.balance_after) == ("STOCK_IN", 20, 20)
    assert (movement.user, movement.reason) == (branch_admin, "Delivery 7")


def test_stock_in_adds_to_existing_batch(manager, stocked, body):
    response = send(manager, STOCK_IN, {**body, "batch_number": "a1", "quantity": 5})
    assert response.status_code == 201
    assert response.data["balance_after"] == 25
    assert Batch.objects.count() == 1
    assert_ledger_matches()


@pytest.mark.parametrize("change", [{"expiry_date": day(91)}, {"cost_price": "9.00"}])
def test_stock_in_with_conflicting_batch_details(manager, stocked, body, change):
    assert send(manager, STOCK_IN, {**body, **change}).status_code == 409
    assert quantity(stocked) == 20


@pytest.mark.parametrize(
    "overrides,field",
    [
        ({"quantity": 0}, "quantity"),
        ({"quantity": -5}, "quantity"),
        ({"quantity": 1.5}, "quantity"),
        ({"quantity": 1_000_001}, "quantity"),
        ({"expiry_date": day(-1)}, "expiry_date"),
        ({"expiry_date": "soon"}, "expiry_date"),
        ({"cost_price": "-1"}, "cost_price"),
        ({"cost_price": "1.005"}, "cost_price"),
        ({"batch_number": " "}, "batch_number"),
        ({"medicine": 999999}, "medicine"),
        ({"branch": None}, "branch"),
    ],
)
def test_stock_in_validation(manager, body, overrides, field):
    response = send(manager, STOCK_IN, {**body, **overrides})
    assert response.status_code == 400 and field in response.data
    assert not Batch.objects.exists() and not StockMovement.objects.exists()


def test_stock_in_rejects_inactive_medicine(manager, medicine, body):
    Medicine.objects.update(is_active=False)
    response = send(manager, STOCK_IN, body)
    assert response.status_code == 400 and "medicine" in response.data


def test_super_admin_must_choose_an_active_branch(root, body, other_branch):
    assert "branch" in send(root, STOCK_IN, body).data
    response = send(root, STOCK_IN, {**body, "branch": other_branch.pk})
    assert response.status_code == 201
    assert Batch.objects.get().branch == other_branch
    other_branch.is_active = False
    other_branch.save()
    response = send(root, STOCK_IN, {**body, "branch": other_branch.pk})
    assert response.status_code == 400 and "branch" in response.data


def test_branches_have_separate_stock(root, manager, stocked, body, other_branch):
    send(root, STOCK_IN, {**body, "branch": other_branch.pk, "quantity": 7})
    assert Batch.objects.count() == 2
    adjust(manager, stocked, -3)
    assert quantity(stocked) == 17
    assert Batch.objects.get(branch=other_branch).quantity == 7


# --- Adjustments ---


@pytest.mark.parametrize("change,expected", [(5, 25), (-5, 15), (-20, 0)])
def test_adjustment(manager, stocked, change, expected):
    response = adjust(manager, stocked, change)
    assert response.status_code == 201
    assert response.data["type"] == "ADJUSTMENT"
    assert (response.data["change"], response.data["balance_after"]) == (change, expected)
    assert quantity(stocked) == expected
    assert_ledger_matches()


def test_stock_cannot_become_negative(manager, stocked):
    response = adjust(manager, stocked, -21)
    assert response.status_code == 409
    assert "20 available" in response.data["detail"]
    assert quantity(stocked) == 20
    assert stocked.movements.count() == 1


@pytest.mark.parametrize(
    "payload,field",
    [
        ({"change": 0, "reason": "x"}, "change"),
        ({"change": "abc", "reason": "x"}, "change"),
        ({"change": -1_000_001, "reason": "x"}, "change"),
        ({"change": -1}, "reason"),
        ({"change": -1, "reason": "  "}, "reason"),
        ({"reason": "x"}, "change"),
    ],
)
def test_adjustment_validation(manager, stocked, payload, field):
    response = send(manager, f"{BATCHES}{stocked.pk}/adjust/", payload)
    assert response.status_code == 400 and field in response.data
    assert quantity(stocked) == 20


def test_expired_stock_can_be_written_off(manager, stocked):
    Batch.objects.update(expiry_date=day(-1))
    assert adjust(manager, stocked, -20, "Expired").status_code == 201
    assert quantity(stocked) == 0


def test_quantity_overflow_is_a_conflict(manager, make_batch):
    batch = make_batch(services.MAX_QUANTITY)
    assert adjust(manager, batch, 1).status_code == 409


# --- Authorization ---


def test_staff_cannot_change_stock_or_read_history(cashier, stocked, body):
    assert send(cashier, STOCK_IN, body).status_code == 403
    assert adjust(cashier, stocked, -1).status_code == 403
    assert cashier.get(MOVEMENTS).status_code == 403
    assert quantity(stocked) == 20


def test_anonymous_gets_401(api, stocked, body):
    assert send(api, STOCK_IN, body).status_code == 401
    assert adjust(api, stocked, 1).status_code == 401
    for url in (MOVEMENTS, LOW, EXPIRING):
        assert api.get(url).status_code == 401


def test_branch_admin_cannot_touch_other_branches(manager, make_batch, other_branch, body):
    foreign = make_batch(10, branch=other_branch)
    assert adjust(manager, foreign, -1).status_code == 404
    real = send(manager, STOCK_IN, {**body, "branch": other_branch.pk})
    fake = send(manager, STOCK_IN, {**body, "branch": 999999})
    assert real.status_code == fake.status_code == 400
    assert real.data["branch"][0].code == fake.data["branch"][0].code
    assert quantity(foreign) == 10
    assert not StockMovement.objects.exists()


def test_inactive_branch_cannot_change_stock(manager, stocked, branch, body):
    branch.is_active = False
    branch.save()
    assert send(manager, STOCK_IN, body).status_code == 403
    assert adjust(manager, stocked, 1).status_code == 403


# --- Idempotency ---


def test_retry_is_applied_once(manager, body):
    key = str(uuid4())
    first, second = (send(manager, STOCK_IN, body, key) for _ in range(2))
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.data == second.data
    batch = Batch.objects.get()
    key = str(uuid4())
    codes = [adjust(manager, batch, -5, key=key).status_code for _ in range(3)]
    assert codes == [201, 200, 200]
    assert quantity(batch) == 15
    assert StockMovement.objects.count() == 2


def test_retry_succeeds_even_if_it_would_now_be_invalid(manager, body):
    key = str(uuid4())
    assert send(manager, STOCK_IN, body, key).status_code == 201
    Medicine.objects.update(is_active=False)
    assert send(manager, STOCK_IN, body, key).status_code == 200


def test_key_reuse_with_a_different_request_is_409(manager, stocked, body):
    key = str(uuid4())
    assert adjust(manager, stocked, -5, key=key).status_code == 201
    assert adjust(manager, stocked, -6, key=key).status_code == 409
    assert send(manager, STOCK_IN, body, key).status_code == 409
    assert quantity(stocked) == 15


def test_keys_belong_to_one_user(manager, root, stocked):
    key = str(uuid4())
    assert adjust(manager, stocked, -5, key=key).status_code == 201
    assert adjust(root, stocked, -5, key=key).status_code == 201
    assert quantity(stocked) == 10


def test_failed_request_does_not_use_up_the_key(manager, stocked):
    key = str(uuid4())
    assert adjust(manager, stocked, -25, key=key).status_code == 409
    adjust(manager, stocked, 10)
    assert adjust(manager, stocked, -25, key=key).status_code == 201
    assert quantity(stocked) == 5


@pytest.mark.parametrize("key", [None, "", "short", "has spaces in it", "x" * 65])
def test_key_is_required_and_validated(manager, stocked, body, key):
    headers = {} if key is None else {"HTTP_IDEMPOTENCY_KEY": key}
    for url in (STOCK_IN, f"{BATCHES}{stocked.pk}/adjust/"):
        response = manager.post(url, body, format="json", **headers)
        assert response.status_code == 400 and "Idempotency-Key" in response.data


# --- Movement history ---


def test_history_is_scoped_and_newest_first(manager, root, stocked, body, other_branch):
    adjust(manager, stocked, -2)
    foreign = send(root, STOCK_IN, {**body, "branch": other_branch.pk}).data["id"]
    rows = manager.get(MOVEMENTS).data["results"]
    assert [r["change"] for r in rows] == [-2, 20]
    assert rows[0]["username"] == "manager"
    assert manager.get(f"{MOVEMENTS}{foreign}/").status_code == 404
    assert manager.get(MOVEMENTS, {"branch": other_branch.pk}).data["count"] == 0
    assert root.get(MOVEMENTS).data["count"] == 3
    assert root.get(MOVEMENTS, {"branch": other_branch.pk}).data["count"] == 1


@pytest.mark.parametrize(
    "params,expected",
    [
        ({"type": "ADJUSTMENT"}, 1),
        ({"type": "STOCK_IN"}, 1),
        ({"date_from": day(0), "date_to": day(0)}, 2),
        ({"date_from": day(1)}, 0),
        ({"date_to": day(-1)}, 0),
        ({"batch": 999999}, 0),
        ({"user": 999999}, 0),
    ],
)
def test_history_filters(manager, stocked, params, expected):
    adjust(manager, stocked, -2)
    assert manager.get(MOVEMENTS, params).data["count"] == expected


def test_history_is_read_only(root, stocked):
    movement = f"{MOVEMENTS}{stocked.movements.get().pk}/"
    assert root.post(MOVEMENTS, {}).status_code == 405
    assert root.patch(movement, {"change": 1}).status_code == 405
    assert root.delete(movement).status_code == 405


@pytest.mark.parametrize(
    "operation", [lambda qs: qs.update(change=1), lambda qs: qs.delete()]
)
def test_database_blocks_editing_history(stocked, operation):
    with pytest.raises(DatabaseError, match="cannot be changed"), transaction.atomic():
        operation(StockMovement.objects.all())
    assert stocked.movements.get().change == 20


@pytest.mark.parametrize(
    "type,change,balance,reason",
    [
        ("STOCK_IN", -1, 1, ""),
        ("SALE", 1, 1, ""),
        ("ADJUSTMENT", 0, 1, "x"),
        ("ADJUSTMENT", 1, 1, ""),
        ("OTHER", 1, 1, "x"),
        ("SALE", -1, -1, ""),
    ],
)
def test_database_rejects_invalid_movements(stocked, staff, type, change, balance, reason):
    with pytest.raises(IntegrityError), transaction.atomic():
        StockMovement.objects.create(
            batch=stocked, type=type, change=change, balance_after=balance,
            reason=reason, user=staff,
        )  # fmt: skip


def test_failure_while_logging_rolls_back_the_quantity(manager, stocked, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(StockMovement.objects, "create", fail)
    manager.raise_request_exception = False
    assert adjust(manager, stocked, -5).status_code == 500
    assert quantity(stocked) == 20


def test_failure_rolls_back_a_new_batch(manager, body, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(StockMovement.objects, "create", fail)
    manager.raise_request_exception = False
    assert send(manager, STOCK_IN, body).status_code == 500
    assert not Batch.objects.exists()


# --- Reports ---


def test_low_stock(cashier, make_batch, category, medicine, other_branch):
    make_batch(10)
    make_batch(50, days=-1)  # expired stock does not count
    plenty = Medicine.objects.create(name="Plenty", category=category, price=1)
    empty = Medicine.objects.create(name="Empty", category=category, price=1)
    elsewhere = Medicine.objects.create(name="Elsewhere", category=category, price=1)
    make_batch(11, medicine=plenty)
    make_batch(0, medicine=empty)
    make_batch(1, medicine=elsewhere, branch=other_branch)

    def listed(**params):
        return [m["name"] for m in cashier.get(LOW, params).data["results"]]

    assert listed() == ["Empty", medicine.name]
    assert listed(threshold=11) == ["Empty", medicine.name, "Plenty"]
    assert listed(threshold=0) == ["Empty"]
    Medicine.objects.filter(pk=empty.pk).update(is_active=False)
    assert listed(threshold=0) == []


def test_low_stock_branch_rules(root, manager, make_batch, branch, other_branch):
    make_batch(1)
    assert root.get(LOW).status_code == 400
    assert root.get(LOW, {"branch": branch.pk}).data["count"] == 1
    assert manager.get(LOW, {"branch": other_branch.pk}).status_code == 400


def test_expiring_soon(cashier, root, make_batch, other_branch):
    today, edge = make_batch(days=0), make_batch(days=30)
    make_batch(days=31)
    make_batch(days=-1)
    make_batch(0, days=5)
    foreign = make_batch(days=5, branch=other_branch)

    def listed(client, **params):
        return [b["id"] for b in client.get(EXPIRING, params).data["results"]]

    assert listed(cashier) == [today.pk, edge.pk]
    assert listed(cashier, days=0) == [today.pk]
    assert listed(root) == [today.pk, foreign.pk, edge.pk]
    assert listed(root, branch=other_branch.pk) == [foreign.pk]
    assert cashier.get(EXPIRING, {"branch": other_branch.pk}).status_code == 400


@pytest.mark.parametrize(
    "url,params",
    [
        (LOW, {"threshold": "-1"}),
        (LOW, {"threshold": "x"}),
        (EXPIRING, {"days": "-1"}),
        (EXPIRING, {"days": "99999999"}),
        (EXPIRING, {"branch": "x"}),
    ],
)
def test_report_parameter_validation(cashier, url, params):
    assert cashier.get(url, params).status_code == 400


# --- Concurrency ---


def run_together(*jobs):
    barrier = threading.Barrier(len(jobs))
    results = []

    def run(job):
        try:
            barrier.wait(timeout=10)
            results.append(job())
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(job,)) for job in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert len(results) == len(jobs), "a request crashed or hung"
    return sorted(results)


@pytest.mark.django_db(transaction=True)
def test_concurrent_removals_cannot_oversell(manager, stocked):
    codes = run_together(
        *[lambda: adjust(manager, stocked, -6).status_code for _ in range(6)]
    )
    assert codes == [201] * 3 + [409] * 3
    assert quantity(stocked) == 2
    assert_ledger_matches()


@pytest.mark.django_db(transaction=True)
def test_concurrent_retries_are_applied_once(manager, stocked):
    key = str(uuid4())
    codes = run_together(
        *[lambda: adjust(manager, stocked, -5, key=key).status_code for _ in range(5)]
    )
    assert codes == [200] * 4 + [201]
    assert quantity(stocked) == 15


@pytest.mark.django_db(transaction=True)
def test_concurrent_stock_in_to_a_new_batch(manager, body):
    codes = run_together(
        *[lambda: send(manager, STOCK_IN, body).status_code for _ in range(5)]
    )
    assert codes == [201] * 5
    assert Batch.objects.get().quantity == 100
    assert_ledger_matches()


@pytest.mark.django_db(transaction=True)
def test_concurrent_stock_in_retries_are_applied_once(manager, body):
    key = str(uuid4())
    codes = run_together(
        *[lambda: send(manager, STOCK_IN, body, key).status_code for _ in range(5)]
    )
    assert codes == [200] * 4 + [201]
    assert Batch.objects.get().quantity == 20


@pytest.mark.django_db(transaction=True)
def test_concurrent_key_reuse_across_batches(manager, make_batch):
    """Different batches share no row lock, so the unique constraint decides."""
    a, b = make_batch(10), make_batch(10)
    key = str(uuid4())
    codes = run_together(
        lambda: adjust(manager, a, -1, key=key).status_code,
        lambda: adjust(manager, b, -1, key=key).status_code,
    )
    assert codes == [201, 409]
    assert sorted([quantity(a), quantity(b)]) == [9, 10]

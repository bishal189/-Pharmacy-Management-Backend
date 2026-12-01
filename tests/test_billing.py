from decimal import Decimal
from uuid import uuid4

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction

from apps.billing import services
from apps.billing.models import Invoice, InvoiceCounter, InvoiceItem, InvoiceItemBatch
from apps.inventory.models import Batch, StockMovement
from apps.medicines.models import Medicine
from tests.helpers import assert_ledger_matches, day, run_together, send

URL = "/api/v1/invoices/"
STOCK_IN = "/api/v1/inventory/stock-in/"


def sell(client, *items, key=None, **extra):
    body = {"items": [{"medicine": m.pk, "quantity": q} for m, q in items], **extra}
    return send(client, URL, body, key)


def quantity(batch):
    return Batch.objects.get(pk=batch.pk).quantity


def taken(response):
    return [
        (b["batch"], b["quantity"])
        for item in response.data["items"]
        for b in item["batches"]
    ]


def assert_nothing_sold():
    for model in (Invoice, InvoiceItem, InvoiceItemBatch, StockMovement, InvoiceCounter):
        assert not model.objects.exists(), model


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
def syrup(category):
    return Medicine.objects.create(name="Syrup", category=category, price=Decimal("7.35"))


@pytest.fixture
def stock(medicine, syrup, make_batch):
    """10 of `medicine` at 2.50 and 10 of `syrup` at 7.35."""
    return make_batch(10), make_batch(10, medicine=syrup)


# --- Creating a sale ---


def test_sale_with_multiple_medicines(cashier, staff, branch, medicine, syrup, stock):
    response = sell(
        cashier, (medicine, 4), (syrup, 2),
        customer_name="Asha", customer_phone="9800000000",
    )  # fmt: skip
    assert response.status_code == 201, response.data
    assert response.data["subtotal"] == response.data["total"] == "24.70"
    assert response.data["discount"] == response.data["tax_amount"] == "0.00"
    assert [quantity(b) for b in stock] == [6, 8]

    invoice = Invoice.objects.get()
    assert (invoice.branch, invoice.cashier, invoice.customer_name) == (branch, staff, "Asha")
    rows = invoice.items.values_list("medicine_name", "unit_price", "quantity", "line_total")
    assert list(rows) == [
        ("Paracetamol 500mg", Decimal("2.50"), 4, Decimal("10.00")),
        ("Syrup", Decimal("7.35"), 2, Decimal("14.70")),
    ]
    for movement in StockMovement.objects.all():
        assert movement.type == "SALE" and movement.user == staff
        assert invoice.number in movement.reason


@pytest.mark.parametrize("fixture", ["manager", "cashier"])
def test_branch_roles_can_sell(request, fixture, medicine, stock):
    assert sell(request.getfixturevalue(fixture), (medicine, 1)).status_code == 201


def test_super_admin_must_choose_an_active_branch(root, medicine, stock, branch):
    assert "branch" in sell(root, (medicine, 1)).data["errors"]
    assert sell(root, (medicine, 1), branch=branch.pk).status_code == 201
    branch.is_active = False
    branch.save()
    response = sell(root, (medicine, 1), branch=branch.pk)
    assert response.status_code == 400 and "branch" in response.data["errors"]


def test_invoice_numbers_are_per_branch_and_gapless(
    cashier, root, medicine, stock, make_batch, branch, other_branch
):
    make_batch(5, branch=other_branch)
    numbers = [sell(cashier, (medicine, 1)).data["number"]]
    assert sell(cashier, (medicine, 500)).status_code == 409
    numbers.append(sell(cashier, (medicine, 1)).data["number"])
    numbers.append(sell(root, (medicine, 1), branch=other_branch.pk).data["number"])
    a, b = branch.pk, other_branch.pk
    assert numbers == [
        f"INV-{a:03d}-000001", f"INV-{a:03d}-000002", f"INV-{b:03d}-000001"
    ]  # fmt: skip


# --- Totals ---


@pytest.mark.parametrize(
    "rate,discount,tax,total",
    [
        ("0", "0", "0.00", "24.70"),
        ("13", "0", "3.21", "27.91"),
        ("13", "4.70", "2.60", "22.60"),
        ("5", "24.70", "0.00", "0.00"),
        ("100", "0", "24.70", "49.40"),
    ],
)
def test_totals(cashier, medicine, syrup, stock, settings, rate, discount, tax, total):
    settings.TAX_RATE_PERCENT = Decimal(rate)
    data = sell(cashier, (medicine, 4), (syrup, 2), discount=discount).data
    assert data["subtotal"] == "24.70"
    assert (data["tax_amount"], data["total"]) == (tax, total)


@pytest.mark.parametrize(
    "amount,rate,expected",
    [
        ("0.10", "5", "0.01"),  # 0.005 rounds up
        ("0.50", "5", "0.03"),  # 0.025 rounds up, where banker's rounding gives 0.02
        ("0.09", "5", "0.00"),
        ("33.33", "13", "4.33"),
        ("9999999999999.99", "12.75", "1275000000000.00"),
    ],
)
def test_tax_rounds_half_up(amount, rate, expected):
    result = services.calculate_tax(Decimal(amount), Decimal(rate))
    assert result == Decimal(expected)


@pytest.mark.parametrize("price", ["0.10", "0.50", "0.90", "1.10", "3.30", "0.00"])
def test_database_agrees_with_python_rounding(cashier, medicine, stock, settings, price):
    settings.TAX_RATE_PERCENT = Decimal("5")
    Medicine.objects.update(price=price)
    assert sell(cashier, (medicine, 1)).status_code == 201


def test_client_cannot_set_prices_or_totals(cashier, medicine, stock):
    body = {
        "items": [
            {"medicine": medicine.pk, "quantity": 2, "unit_price": "0.01", "line_total": "0"}
        ],
        "subtotal": "0.01",
        "tax_rate": "0",
        "total": "0.01",
    }
    response = send(cashier, URL, body)
    assert response.status_code == 201 and response.data["total"] == "5.00"


def test_invoice_keeps_the_name_and_price_at_sale(cashier, medicine, stock):
    pk = sell(cashier, (medicine, 2)).data["id"]
    Medicine.objects.update(price=99)
    Medicine.objects.filter(pk=medicine.pk).update(name="Renamed")
    data = cashier.get(f"{URL}{pk}/").data
    assert data["total"] == "5.00"
    assert data["items"][0]["medicine_name"] == "Paracetamol 500mg"


# --- Batch selection ---


def test_earliest_expiry_is_sold_first(cashier, medicine, make_batch):
    late, soon, middle = (make_batch(5, days=d) for d in (90, 10, 40))
    response = sell(cashier, (medicine, 12))
    assert taken(response) == [(soon.pk, 5), (middle.pk, 5), (late.pk, 2)]
    assert [quantity(b) for b in (soon, middle, late)] == [0, 0, 3]


def test_expired_stock_is_never_sold(cashier, medicine, make_batch):
    expired, valid = make_batch(50, days=-1), make_batch(5, days=0)
    response = sell(cashier, (medicine, 6))
    assert response.status_code == 409
    assert "requested 6, available 5" in response.data["detail"]
    assert taken(sell(cashier, (medicine, 5))) == [(valid.pk, 5)]
    assert quantity(expired) == 50


def test_other_branches_stock_is_not_used(cashier, medicine, make_batch, other_branch):
    foreign = make_batch(100, branch=other_branch)
    assert sell(cashier, (medicine, 1)).status_code == 409
    assert quantity(foreign) == 100


def test_exact_stock_can_be_sold(cashier, medicine, stock):
    assert sell(cashier, (medicine, 10)).status_code == 201
    assert quantity(stock[0]) == 0
    assert sell(cashier, (medicine, 1)).status_code == 409


def test_one_short_item_fails_the_whole_sale(cashier, medicine, syrup, stock):
    response = sell(cashier, (medicine, 5), (syrup, 11))
    assert response.status_code == 409
    assert "Syrup (requested 11, available 10)" in response.data["detail"]
    assert "Paracetamol" not in response.data["detail"]
    assert [quantity(b) for b in stock] == [10, 10]
    assert_nothing_sold()


def test_ledger_matches_after_sales(manager, cashier, medicine):
    for number, days in (("A", 5), ("B", 50)):
        body = {
            "medicine": medicine.pk, "batch_number": number, "quantity": 10,
            "expiry_date": day(days), "cost_price": "1",
        }  # fmt: skip
        assert send(manager, STOCK_IN, body).status_code == 201
    for amount in (3, 9, 1):
        assert sell(cashier, (medicine, amount)).status_code == 201
    assert_ledger_matches()


# --- Validation ---


@pytest.mark.parametrize(
    "body,field",
    [
        ({}, "items"),
        ({"items": []}, "items"),
        ({"items": "x"}, "items"),
        ({"items": [{"medicine": 1}]}, "items"),
        ({"items": [{"medicine": 1, "quantity": 0}]}, "items"),
        ({"items": [{"medicine": 1, "quantity": -1}]}, "items"),
        ({"items": [{"medicine": 1, "quantity": 1.5}]}, "items"),
        ({"items": [{"medicine": 999999, "quantity": 1}]}, "items"),
        ({"items": [{"medicine": i, "quantity": 1} for i in range(1, 102)]}, "items"),
    ],
)
def test_item_validation(cashier, body, field):
    response = send(cashier, URL, body)
    assert response.status_code == 400 and field in response.data["errors"]


@pytest.mark.parametrize(
    "extra,field",
    [
        ({"discount": "-1"}, "discount"),
        ({"discount": "1.005"}, "discount"),
        ({"discount": "2.51"}, "discount"),
        ({"discount": "NaN"}, "discount"),
        ({"customer_phone": "call me"}, "customer_phone"),
        ({"customer_name": "x" * 151}, "customer_name"),
        ({"branch": None}, "branch"),
    ],
)
def test_sale_validation(cashier, medicine, stock, extra, field):
    response = sell(cashier, (medicine, 1), **extra)
    assert response.status_code == 400 and field in response.data["errors"]
    assert quantity(stock[0]) == 10
    assert_nothing_sold()


def test_duplicate_medicine_is_rejected(cashier, medicine, stock):
    response = sell(cashier, (medicine, 1), (medicine, 2))
    assert response.status_code == 400
    assert "more than once" in str(response.data["errors"]["items"])
    assert_nothing_sold()


def test_inactive_medicine_cannot_be_sold(cashier, medicine, stock):
    Medicine.objects.update(is_active=False)
    response = sell(cashier, (medicine, 1))
    assert response.status_code == 400 and "items" in response.data["errors"]


# --- Access ---


def test_anonymous_gets_401(api, medicine, stock):
    assert api.get(URL).status_code == 401
    assert sell(api, (medicine, 1)).status_code == 401


def test_cannot_sell_from_another_branch(manager, medicine, make_batch, other_branch):
    make_batch(10, branch=other_branch)
    real = sell(manager, (medicine, 1), branch=other_branch.pk)
    fake = sell(manager, (medicine, 1), branch=999999)
    assert real.status_code == fake.status_code == 400
    assert real.data["errors"]["branch"][0].code == fake.data["errors"]["branch"][0].code
    assert_nothing_sold()


def test_inactive_branch_cannot_sell(cashier, medicine, stock, branch):
    branch.is_active = False
    branch.save()
    assert sell(cashier, (medicine, 1)).status_code == 403


def test_invoices_are_scoped(cashier, root, medicine, stock, make_batch, other_branch):
    make_batch(5, branch=other_branch)
    own = sell(cashier, (medicine, 1)).data["id"]
    foreign = sell(root, (medicine, 1), branch=other_branch.pk).data["id"]
    assert [r["id"] for r in cashier.get(URL).data["results"]] == [own]
    assert cashier.get(f"{URL}{own}/").status_code == 200
    assert cashier.get(f"{URL}{foreign}/").status_code == 404
    assert cashier.get(URL, {"branch": other_branch.pk}).data["count"] == 0
    assert root.get(URL).data["count"] == 2


@pytest.mark.parametrize("method", ["put", "patch", "delete"])
def test_invoices_cannot_be_changed_through_the_api(root, cashier, medicine, stock, method):
    pk = sell(cashier, (medicine, 1)).data["id"]
    assert getattr(root, method)(f"{URL}{pk}/", {}).status_code == 405


@pytest.mark.parametrize(
    "params,expected",
    [
        ({"search": "Asha"}, 1),
        ({"search": "-000002"}, 1),
        ({"date_from": day(0), "date_to": day(0)}, 2),
        ({"date_from": day(1)}, 0),
        ({"cashier": 999999}, 0),
    ],
)
def test_invoice_filters(cashier, medicine, stock, params, expected):
    sell(cashier, (medicine, 1), customer_name="Asha")
    sell(cashier, (medicine, 1))
    assert cashier.get(URL, params).data["count"] == expected


def test_detail_query_count_does_not_grow(
    cashier, category, make_batch, django_assert_max_num_queries
):
    meds = [
        Medicine.objects.create(name=f"M{i}", category=category, price=1) for i in range(8)
    ]
    for m in meds:
        make_batch(5, medicine=m)
    pk = sell(cashier, *[(m, 1) for m in meds]).data["id"]
    # Authentication, branch, invoice, items, item batches, batches.
    with django_assert_max_num_queries(6):
        cashier.get(f"{URL}{pk}/")


# --- Idempotency ---


def test_retry_returns_the_original_invoice(cashier, medicine, stock):
    key = str(uuid4())
    responses = [sell(cashier, (medicine, 3), key=key) for _ in range(3)]
    assert [r.status_code for r in responses] == [201, 200, 200]
    assert responses[0].data == responses[1].data == responses[2].data
    assert quantity(stock[0]) == 7
    assert Invoice.objects.count() == 1


def test_retry_works_after_stock_and_prices_change(cashier, medicine, stock):
    key = str(uuid4())
    assert sell(cashier, (medicine, 10), key=key).status_code == 201
    Medicine.objects.update(price=99, is_active=False)
    response = sell(cashier, (medicine, 10), key=key)
    assert response.status_code == 200 and response.data["total"] == "25.00"


def test_key_reuse_with_a_different_sale_is_409(cashier, medicine, syrup, stock):
    key = str(uuid4())
    assert sell(cashier, (medicine, 1), key=key).status_code == 201
    assert sell(cashier, (medicine, 2), key=key).status_code == 409
    assert sell(cashier, (syrup, 1), key=key).status_code == 409
    assert sell(cashier, (medicine, 1), key=key, discount="1").status_code == 409
    assert Invoice.objects.count() == 1


def test_keys_belong_to_one_cashier(cashier, manager, medicine, stock):
    key = str(uuid4())
    assert sell(cashier, (medicine, 1), key=key).status_code == 201
    assert sell(manager, (medicine, 1), key=key).status_code == 201
    assert quantity(stock[0]) == 8


def test_failed_sale_does_not_use_up_the_key(cashier, medicine, stock, make_batch):
    key = str(uuid4())
    assert sell(cashier, (medicine, 11), key=key).status_code == 409
    make_batch(5)
    assert sell(cashier, (medicine, 11), key=key).status_code == 201


@pytest.mark.parametrize("key", [None, "", "short", "x" * 65])
def test_key_is_required(cashier, medicine, stock, key):
    headers = {} if key is None else {"HTTP_IDEMPOTENCY_KEY": key}
    body = {"items": [{"medicine": medicine.pk, "quantity": 1}]}
    response = cashier.post(URL, body, format="json", **headers)
    assert response.status_code == 400 and "Idempotency-Key" in response.data["errors"]


# --- Failures roll everything back ---


def fail(*args, **kwargs):
    raise RuntimeError("boom")


@pytest.mark.parametrize(
    "target",
    [
        "next_invoice_number",
        "Invoice.objects.create",
        "InvoiceItem.objects.bulk_create",
        "record_movement",
        "InvoiceItemBatch.objects.bulk_create",
    ],
)
@pytest.mark.django_db(transaction=True)
def test_failure_at_any_step_changes_nothing(cashier, medicine, stock, monkeypatch, target):
    monkeypatch.setattr(f"apps.billing.services.{target}", fail)
    cashier.raise_request_exception = False
    key = str(uuid4())
    assert sell(cashier, (medicine, 2), key=key).status_code == 500
    assert quantity(stock[0]) == 10
    assert_nothing_sold()
    # The same request can be retried safely afterwards.
    monkeypatch.undo()
    assert sell(cashier, (medicine, 2), key=key).status_code == 201
    assert quantity(stock[0]) == 8


@pytest.mark.django_db(transaction=True)
def test_failure_halfway_through_deductions(cashier, medicine, syrup, stock, monkeypatch):
    real, calls = services.record_movement, []

    def second_call_fails(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            fail()
        return real(*args, **kwargs)

    monkeypatch.setattr(services, "record_movement", second_call_fails)
    cashier.raise_request_exception = False
    assert sell(cashier, (medicine, 2), (syrup, 2)).status_code == 500
    assert len(calls) == 2
    assert [quantity(b) for b in stock] == [10, 10]
    assert_nothing_sold()


# --- Database rules ---


@pytest.mark.parametrize("model", [Invoice, InvoiceItem, InvoiceItemBatch])
@pytest.mark.parametrize("operation", ["update", "delete"])
def test_database_blocks_changing_invoices(cashier, medicine, stock, model, operation):
    sell(cashier, (medicine, 1))
    table = model._meta.db_table
    sql = {
        "update": f"UPDATE {table} SET id = id",
        "delete": f"DELETE FROM {table}",
    }[operation]
    with pytest.raises(DatabaseError, match="cannot be changed"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(sql)


@pytest.fixture
def invoice_values(branch, staff):
    return {
        "number": "X", "branch": branch, "cashier": staff, "subtotal": 10, "discount": 0,
        "tax_rate": 10, "tax_amount": 1, "total": 11, "idempotency_key": "k" * 8,
    }  # fmt: skip


@pytest.mark.parametrize(
    "change,constraint",
    [
        ({"discount": -1, "tax_amount": "1.10", "total": "12.10"}, "invoice_discount_valid"),
        ({"discount": 11, "tax_amount": "-0.10", "total": "-1.10"}, "invoice_discount_valid"),
        ({"tax_rate": 101, "tax_amount": "10.10", "total": "20.10"}, "invoice_tax_rate_valid"),
        ({"tax_amount": 2, "total": 12}, "invoice_tax_correct"),
        ({"total": 10}, "invoice_total_correct"),
    ],
)
def test_database_rejects_wrong_invoice_amounts(invoice_values, change, constraint):
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        Invoice.objects.create(**{**invoice_values, **change})


@pytest.mark.parametrize(
    "change,constraint",
    [
        ({"quantity": 0, "line_total": 0}, "item_values_valid"),
        ({"unit_price": -1, "line_total": -2}, "item_values_valid"),
        ({"line_total": 11}, "item_total_correct"),
    ],
)
def test_database_rejects_wrong_items(invoice_values, medicine, change, constraint):
    values = {"medicine": medicine, "unit_price": 5, "quantity": 2, "line_total": 10}
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        invoice = Invoice.objects.create(**invoice_values)
        InvoiceItem.objects.create(invoice=invoice, **{**values, **change})


@pytest.mark.parametrize(
    "case,message",
    [
        ("no_items", "match its items"),
        ("wrong_subtotal", "match its items"),
        ("no_batches", "match their batches"),
        ("wrong_batch_quantity", "match their batches"),
        ("wrong_movement", "match its stock movements"),
        ("foreign_batch", "match its stock movements"),
        ("wrong_medicine", "match its stock movements"),
    ],
)
@pytest.mark.django_db(transaction=True)
def test_database_checks_the_whole_sale_at_commit(
    invoice_values, medicine, syrup, make_batch, other_branch, staff, case, message
):
    batch = make_batch(10)
    foreign = make_batch(10, branch=other_branch)
    wrong = make_batch(10, medicine=syrup)
    source = {"foreign_batch": foreign, "wrong_medicine": wrong}.get(case, batch)
    price = 4 if case == "wrong_subtotal" else 5
    used = 1 if case == "wrong_batch_quantity" else 2
    change = -1 if case == "wrong_movement" else -used
    with pytest.raises(IntegrityError, match=message), transaction.atomic():
        invoice = Invoice.objects.create(**invoice_values)
        if case != "no_items":
            item = InvoiceItem.objects.create(
                invoice=invoice, medicine=medicine, unit_price=price, quantity=2,
                line_total=price * 2,
            )  # fmt: skip
            if case != "no_batches":
                movement = StockMovement.objects.create(
                    batch=source, type="SALE", change=change, balance_after=8, user=staff
                )
                InvoiceItemBatch.objects.create(
                    item=item, batch=source, movement=movement, quantity=used
                )
    assert_nothing_sold()


# --- Concurrency ---


@pytest.mark.django_db(transaction=True)
def test_only_one_sale_gets_the_last_unit(cashier, medicine, make_batch):
    batch = make_batch(1)
    codes = run_together(*[lambda: sell(cashier, (medicine, 1)).status_code] * 6)
    assert codes == [201] + [409] * 5
    assert quantity(batch) == 0
    assert Invoice.objects.count() == StockMovement.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_retries_create_one_invoice(cashier, medicine, stock):
    key = str(uuid4())
    codes = run_together(*[lambda: sell(cashier, (medicine, 2), key=key).status_code] * 6)
    assert codes == [200] * 5 + [201]
    assert quantity(stock[0]) == 8
    assert Invoice.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_retries_that_empty_the_stock(cashier, medicine, stock):
    key = str(uuid4())
    codes = run_together(*[lambda: sell(cashier, (medicine, 10), key=key).status_code] * 4)
    assert codes == [200] * 3 + [201]


@pytest.mark.django_db(transaction=True)
def test_concurrent_key_reuse_for_different_sales(cashier, medicine, syrup, stock):
    key = str(uuid4())
    codes = run_together(
        lambda: sell(cashier, (medicine, 1), key=key).status_code,
        lambda: sell(cashier, (syrup, 1), key=key).status_code,
    )
    assert codes == [201, 409]
    assert Invoice.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_opposite_item_order_does_not_deadlock(cashier, medicine, syrup, make_batch):
    batches = [make_batch(50), make_batch(50, medicine=syrup)]
    jobs = [
        lambda: sell(cashier, (medicine, 1), (syrup, 1)).status_code,
        lambda: sell(cashier, (syrup, 1), (medicine, 1)).status_code,
    ] * 4
    for _ in range(3):
        assert run_together(*jobs) == [201] * 8
    assert [quantity(b) for b in batches] == [26, 26]


@pytest.mark.django_db(transaction=True)
def test_concurrent_first_sales_get_unique_numbers(cashier, medicine, syrup, make_batch):
    make_batch(50)
    make_batch(50, medicine=syrup)
    # Different medicines share no batch lock, so only the counter separates them.
    run_together(
        *[lambda: sell(cashier, (medicine, 1)).status_code] * 3,
        *[lambda: sell(cashier, (syrup, 1)).status_code] * 3,
    )
    numbers = Invoice.objects.order_by("number").values_list("number", flat=True)
    assert [int(n[-6:]) for n in numbers] == [1, 2, 3, 4, 5, 6]


@pytest.mark.django_db(transaction=True)
def test_sales_and_stock_changes_together(manager, cashier, medicine):
    body = {
        "medicine": medicine.pk, "batch_number": "A", "quantity": 20,
        "expiry_date": day(30), "cost_price": "1",
    }  # fmt: skip
    batch_id = send(manager, STOCK_IN, body).data["batch"]
    adjust = {"change": -1, "reason": "Damaged"}
    codes = run_together(
        *[lambda: sell(cashier, (medicine, 2)).status_code] * 3,
        *[lambda: send(manager, STOCK_IN, body).status_code] * 2,
        *[
            lambda: send(manager, f"/api/v1/batches/{batch_id}/adjust/", adjust).status_code
        ] * 2,
    )  # fmt: skip
    assert codes == [201] * 7
    assert Batch.objects.get().quantity == 20 - 6 + 40 - 2
    assert_ledger_matches()

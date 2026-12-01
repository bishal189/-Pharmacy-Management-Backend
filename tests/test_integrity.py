import threading
import time
from io import StringIO
from uuid import uuid4

import pytest
from django.apps import apps
from django.core.management import CommandError, call_command
from django.db import OperationalError, connection, models, transaction

from apps.billing.management.commands.check_integrity import CHECKS
from apps.billing.models import Invoice, InvoiceCounter
from apps.common.exceptions import exception_handler
from apps.inventory.models import Batch, StockMovement
from apps.medicines.models import Medicine
from tests.helpers import day, run_together, send

INVOICES = "/api/v1/invoices/"
STOCK_IN = "/api/v1/inventory/stock-in/"


@pytest.fixture
def cashier(client_for, staff):
    return client_for(staff)


@pytest.fixture
def manager(client_for, branch_admin):
    return client_for(branch_admin)


def sell(client, *medicines, quantity=1, key=None):
    items = [{"medicine": m.pk, "quantity": quantity} for m in medicines]
    return send(client, INVOICES, {"items": items}, key)


# --- Lock timeouts and deadlocks ---


def test_connection_settings(db):
    with connection.cursor() as cursor:
        cursor.execute("SELECT setting FROM pg_settings WHERE name = 'lock_timeout'")
        configured = connection.settings_dict["OPTIONS"]["options"]
        timeout = cursor.fetchone()[0]
        assert int(timeout) > 0 and configured == f"-c lock_timeout={timeout}"
        cursor.execute("SHOW transaction_isolation")
        assert cursor.fetchone()[0] == "read committed"


def start(job, *setup_sql):
    """Run a request in another thread, with its own database connection."""
    results = []

    def run():
        try:
            with connection.cursor() as cursor:
                for sql in setup_sql:
                    cursor.execute(sql)
            results.append(job())
        finally:
            connection.close()

    thread = threading.Thread(target=run)
    thread.start()
    return thread, results


def wait_until_blocked():
    deadline = time.monotonic() + 5
    with connection.cursor() as cursor:
        while time.monotonic() < deadline:
            cursor.execute("SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted)")
            if cursor.fetchone()[0]:
                return
            time.sleep(0.02)
    raise AssertionError("the request never waited for a lock")


def assert_retryable(response):
    assert response.status_code == 503
    assert response["Retry-After"] == "1"
    assert "retry" in response.data["detail"].lower()


@pytest.mark.django_db(transaction=True)
def test_lock_timeout_is_retryable_and_changes_nothing(cashier, medicine, make_batch):
    batch = make_batch(10)
    key = str(uuid4())
    with transaction.atomic():
        Batch.objects.select_for_update().get(pk=batch.pk)
        thread, results = start(
            lambda: sell(cashier, medicine, quantity=2, key=key),
            "SET lock_timeout = '300ms'",
        )
        thread.join(timeout=20)
    assert_retryable(results[0])
    assert not Invoice.objects.exists() and not StockMovement.objects.exists()

    assert sell(cashier, medicine, quantity=2, key=key).status_code == 201
    batch.refresh_from_db()
    assert batch.quantity == 8


@pytest.mark.django_db(transaction=True)
def test_deadlock_is_retryable_and_changes_nothing(
    cashier, category, medicine, make_batch
):
    syrup = Medicine.objects.create(name="Syrup", category=category, price=1)
    first, second = make_batch(10), make_batch(10, medicine=syrup)
    with transaction.atomic():
        with connection.cursor() as cursor:
            # Make the sale, not this transaction, the one PostgreSQL aborts.
            cursor.execute("SET LOCAL deadlock_timeout = '10s'")
        Batch.objects.select_for_update().get(pk=second.pk)
        thread, results = start(
            lambda: sell(cashier, medicine, syrup), "SET deadlock_timeout = '1s'"
        )
        wait_until_blocked()
        # The sale holds `first` and waits for `second`; complete the cycle.
        Batch.objects.select_for_update().get(pk=first.pk)
        thread.join(timeout=20)
    assert_retryable(results[0])
    assert not Invoice.objects.exists() and not InvoiceCounter.objects.exists()
    assert list(Batch.objects.values_list("quantity", flat=True)) == [10, 10]
    assert sell(cashier, medicine, syrup).status_code == 201


@pytest.mark.django_db(transaction=True)
def test_stock_adjustment_lock_timeout_is_retryable(manager, make_batch):
    batch = make_batch(10)
    body = {"change": -1, "reason": "Damaged"}
    with transaction.atomic():
        Batch.objects.select_for_update().get(pk=batch.pk)
        thread, results = start(
            lambda: send(manager, f"/api/v1/batches/{batch.pk}/adjust/", body),
            "SET lock_timeout = '300ms'",
        )
        thread.join(timeout=20)
    assert_retryable(results[0])
    assert not StockMovement.objects.exists()


@pytest.mark.parametrize("sqlstate,code", [("40001", 503), ("40P01", 503), ("55P03", 503)])
def test_retryable_codes(db, sqlstate, code):
    exc = OperationalError()
    exc.__cause__ = type("Cause", (Exception,), {"sqlstate": sqlstate})()
    assert exception_handler(exc, {}).status_code == code


@pytest.mark.parametrize("sqlstate", ["57014", "53300", None])
def test_other_operational_errors_are_not_hidden(db, sqlstate):
    exc = OperationalError()
    exc.__cause__ = type("Cause", (Exception,), {"sqlstate": sqlstate})()
    assert exception_handler(exc, {}) is None


# --- Schema rules that new models must also follow ---


def project_models():
    return [m for m in apps.get_models() if m.__module__.startswith("apps.")]


def test_every_foreign_key_is_protected():
    for model in project_models():
        for field in model._meta.get_fields():
            if isinstance(field, models.ForeignKey):
                assert field.remote_field.on_delete is models.PROTECT, field


def test_every_foreign_key_is_indexed(db):
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT c.conname FROM pg_constraint c
            WHERE c.contype = 'f' AND NOT EXISTS (
                SELECT 1 FROM pg_index i
                WHERE i.indrelid = c.conrelid AND i.indkey[0] = c.conkey[1]
            )
            """
        )
        assert cursor.fetchall() == []


# --- check_integrity command ---


def check():
    out = StringIO()
    try:
        call_command("check_integrity", stdout=out)
    except CommandError:
        return out.getvalue(), False
    return out.getvalue(), True


@pytest.fixture
def sold(manager, cashier, medicine):
    for number in ("A", "B"):
        body = {
            "medicine": medicine.pk, "batch_number": number, "quantity": 10,
            "expiry_date": day(30), "cost_price": "1",
        }  # fmt: skip
        assert send(manager, STOCK_IN, body).status_code == 201
    response = sell(cashier, medicine, quantity=12)
    assert response.status_code == 201
    batch = Batch.objects.order_by("pk").last()
    body = {"change": -1, "reason": "Damaged"}
    assert send(manager, f"/api/v1/batches/{batch.pk}/adjust/", body).status_code == 201


def test_check_passes_on_an_empty_database(db):
    assert check()[1] is True


def test_check_passes_after_normal_use(sold):
    output, ok = check()
    assert ok, output
    assert output.count("ok    ") == len(CHECKS)


TITLES = list(CHECKS)
CORRUPTIONS = {
    TITLES[0]: "UPDATE inventory_batch SET quantity = quantity + 1",
    TITLES[1]: "UPDATE inventory_stockmovement SET balance_after = balance_after + 1",
    TITLES[2]: "DELETE FROM billing_invoiceitembatch",
    TITLES[3]: "DELETE FROM billing_invoiceitembatch; DELETE FROM billing_invoiceitem",
    TITLES[4]: "UPDATE billing_invoiceitembatch SET quantity = quantity + 1",
    TITLES[5]: "UPDATE inventory_stockmovement SET change = change - 1 WHERE type = 'SALE'",
    TITLES[6]: "UPDATE billing_invoicecounter SET last_number = 5",
}


@pytest.mark.parametrize("title", TITLES)
def test_check_detects_corruption(sold, title):
    with connection.cursor() as cursor:
        # Simulates manual tampering: skips triggers, which would block these edits.
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute("SET LOCAL session_replication_role = replica")
        cursor.execute(CORRUPTIONS[title])
    output, ok = check()
    assert not ok
    assert f"FAIL  {title}" in output


@pytest.mark.django_db(transaction=True)
def test_check_passes_while_sales_are_running(manager, cashier, medicine):
    body = {
        "medicine": medicine.pk, "batch_number": "A", "quantity": 500,
        "expiry_date": day(30), "cost_price": "1",
    }  # fmt: skip
    send(manager, STOCK_IN, body)

    def sell_many():
        return all(sell(cashier, medicine).status_code == 201 for _ in range(8))

    def check_many():
        return all(check()[1] for _ in range(15))

    assert run_together(sell_many, sell_many, check_many) == [True] * 3
    assert check()[1]


@pytest.mark.django_db(transaction=True)
def test_check_uses_one_read_only_snapshot(monkeypatch):
    sql = """
        SELECT 1 WHERE current_setting('transaction_isolation') <> 'repeatable read'
        OR current_setting('transaction_read_only') <> 'on'
    """
    monkeypatch.setitem(CHECKS, "Not a read-only snapshot", sql)
    output, ok = check()
    assert ok, output

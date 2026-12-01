"""Creating a sale. Everything happens in one transaction, or not at all.

Lock order: idempotency key, then batches by ID, then the branch's invoice counter.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import connection, transaction
from rest_framework.exceptions import ValidationError

from apps.common.exceptions import Conflict
from apps.common.idempotency import hash_request, lock_key
from apps.inventory.models import StockMovement
from apps.inventory.services import InsufficientStock, lock_sellable_batches, record_movement
from apps.medicines.models import Medicine

from .models import Invoice, InvoiceItem, InvoiceItemBatch

CENT = Decimal("0.01")


def calculate_tax(amount, rate):
    """Tax is rounded once per invoice, half up, to two decimals."""
    return (amount * rate / 100).quantize(CENT, rounding=ROUND_HALF_UP)


def next_invoice_number(branch):
    """Gapless per branch: a rolled back sale gives its number back."""
    # One atomic statement, so concurrent first sales cannot both create the row.
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO billing_invoicecounter (branch_id, last_number) VALUES (%s, 1)
            ON CONFLICT (branch_id)
            DO UPDATE SET last_number = billing_invoicecounter.last_number + 1
            RETURNING last_number
            """,
            [branch.pk],
        )
        number = cursor.fetchone()[0]
    # Uses the branch ID because its code can be renamed and reused.
    return f"INV-{branch.pk:03d}-{number:06d}"


def _load_medicines(quantities):
    medicines = Medicine.objects.filter(is_active=True).in_bulk(quantities.keys())
    unknown = sorted(quantities.keys() - medicines.keys())
    if unknown:
        ids = ", ".join(map(str, unknown))
        raise ValidationError({"items": [f"Unknown or inactive medicine ID: {ids}."]})
    return medicines


def _allocate(branch, quantities, medicines):
    """Pick earliest-expiring batches: {medicine_id: [(batch, quantity), ...]}."""
    available = {}
    for batch in lock_sellable_batches(branch, quantities.keys()):
        available.setdefault(batch.medicine_id, []).append(batch)

    allocation, shortages = {}, []
    for medicine_id, wanted in quantities.items():
        batches = available.get(medicine_id, [])
        in_stock = sum(b.quantity for b in batches)
        if in_stock < wanted:
            name = medicines[medicine_id].name
            shortages.append(f"{name} (requested {wanted}, available {in_stock})")
            continue
        parts = []
        for batch in sorted(batches, key=lambda b: (b.expiry_date, b.pk)):
            take = min(batch.quantity, wanted)
            parts.append((batch, take))
            wanted -= take
            if not wanted:
                break
        allocation[medicine_id] = parts
    if shortages:
        raise InsufficientStock(f"Not enough stock: {'; '.join(shortages)}.")
    return allocation


@transaction.atomic
def create_sale(*, user, branch, items, discount, customer_name, customer_phone, key):
    """Create an invoice and deduct its stock. Returns (invoice, created)."""
    quantities = {item["medicine"]: item["quantity"] for item in items}
    request_hash = hash_request(
        "sale",
        [branch.pk, sorted(quantities.items()), discount, customer_name, customer_phone],
    )
    # Retries of one request wait here, so only the first can deduct stock.
    lock_key(user, key)
    existing = Invoice.objects.filter(cashier=user, idempotency_key=key).first()
    if existing:
        if existing.request_hash != request_hash:
            raise Conflict(
                "This Idempotency-Key was already used for a different request."
            )
        return existing, False

    if not branch.is_active:
        raise ValidationError({"branch": ["This branch is inactive."]})
    medicines = _load_medicines(quantities)
    allocation = _allocate(branch, quantities, medicines)

    subtotal = sum(
        (medicines[pk].price * quantity for pk, quantity in quantities.items()), Decimal(0)
    )
    if discount > subtotal:
        raise ValidationError({"discount": ["The discount cannot exceed the subtotal."]})
    tax_rate = settings.TAX_RATE_PERCENT
    tax_amount = calculate_tax(subtotal - discount, tax_rate)

    invoice = Invoice.objects.create(
        number=next_invoice_number(branch),
        branch=branch,
        cashier=user,
        customer_name=customer_name,
        customer_phone=customer_phone,
        subtotal=subtotal,
        discount=discount,
        tax_rate=tax_rate,
        tax_amount=tax_amount,
        total=subtotal - discount + tax_amount,
        idempotency_key=key,
        request_hash=request_hash,
    )
    lines = InvoiceItem.objects.bulk_create(
        InvoiceItem(
            invoice=invoice,
            medicine=medicines[pk],
            medicine_name=medicines[pk].name,
            unit_price=medicines[pk].price,
            quantity=quantity,
            line_total=medicines[pk].price * quantity,
        )
        for pk, quantity in quantities.items()
    )
    InvoiceItemBatch.objects.bulk_create(
        InvoiceItemBatch(
            item=line,
            batch=batch,
            quantity=taken,
            movement=record_movement(
                batch,
                type=StockMovement.Type.SALE,
                change=-taken,
                user=user,
                reason=f"Invoice {invoice.number}",
            ),
        )
        for line in lines
        for batch, taken in allocation[line.medicine_id]
    )
    return invoice, True

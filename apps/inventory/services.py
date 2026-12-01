"""The only code that may change `Batch.quantity`.

Every change locks the batch row and writes a movement in the same transaction.
Lock order: medicine, then batches by ID. Keep to it everywhere, to avoid deadlocks.
"""

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.common.exceptions import Conflict
from apps.common.idempotency import hash_request
from apps.medicines.models import Medicine

from .models import Batch, StockMovement

MAX_QUANTITY = 2_147_483_647  # PostgreSQL integer


class InsufficientStock(Conflict):
    default_detail = "Not enough stock."
    default_code = "insufficient_stock"


def record_movement(batch, *, type, change, user, reason="", key=None, request_hash=""):
    """Apply a change to a batch that the caller has already locked."""
    balance = batch.quantity + change
    if balance < 0:
        raise InsufficientStock(
            f"Not enough stock: {batch.quantity} available in batch {batch.batch_number}."
        )
    if balance > MAX_QUANTITY:
        raise Conflict("The resulting quantity is too large.")
    batch.quantity = balance
    batch.save(update_fields=["quantity", "updated_at"])
    return StockMovement.objects.create(
        batch=batch,
        type=type,
        change=change,
        balance_after=balance,
        reason=reason,
        user=user,
        idempotency_key=key,
        request_hash=request_hash,
    )


def lock_sellable_batches(branch, medicine_ids):
    """Lock the unexpired, non-empty batches of these medicines, in ID order."""
    return list(
        Batch.objects.select_for_update(no_key=True)
        .filter(
            branch=branch,
            medicine_id__in=list(medicine_ids),
            quantity__gt=0,
            expiry_date__gte=timezone.localdate(),
        )
        .order_by("pk")
    )


def _find_replay(user, key, request_hash):
    movement = StockMovement.objects.filter(user=user, idempotency_key=key).first()
    if movement and movement.request_hash != request_hash:
        raise Conflict("This Idempotency-Key was already used for a different request.")
    return movement


@transaction.atomic
def stock_in(
    *, user, branch, medicine, batch_number, expiry_date, cost_price, quantity, reason, key
):
    """Add stock to a new or existing batch. Returns (movement, created)."""
    request_hash = hash_request(
        "stock_in",
        [branch.pk, medicine.pk, batch_number, expiry_date, cost_price, quantity, reason],
    )
    # Locking the medicine serializes requests that would create the same batch, and
    # stops it being deactivated meanwhile. Check for a replay only once it is held.
    medicine = Medicine.objects.select_for_update(no_key=True).get(pk=medicine.pk)
    replay = _find_replay(user, key, request_hash)
    if replay:
        return replay, False

    if not medicine.is_active:
        raise ValidationError({"medicine": ["This medicine is inactive."]})
    if not branch.is_active:
        raise ValidationError({"branch": ["This branch is inactive."]})
    if expiry_date < timezone.localdate():
        raise ValidationError({"expiry_date": ["This batch has already expired."]})

    batch = (
        Batch.objects.select_for_update(no_key=True)
        .filter(branch=branch, medicine=medicine, batch_number__iexact=batch_number)
        .first()
    )
    if batch is None:
        batch = Batch.objects.create(
            branch=branch,
            medicine=medicine,
            batch_number=batch_number,
            expiry_date=expiry_date,
            cost_price=cost_price,
        )
    elif (batch.expiry_date, batch.cost_price) != (expiry_date, cost_price):
        raise Conflict(
            "This batch already exists with a different expiry date or cost price."
        )
    movement = record_movement(
        batch,
        type=StockMovement.Type.STOCK_IN,
        change=quantity,
        user=user,
        reason=reason,
        key=key,
        request_hash=request_hash,
    )
    return movement, True


@transaction.atomic
def adjust_stock(*, user, batch, change, reason, key):
    """Correct a batch's quantity up or down. Returns (movement, created)."""
    request_hash = hash_request("adjust", [batch.pk, change, reason])
    batch = Batch.objects.select_for_update(no_key=True).get(pk=batch.pk)
    replay = _find_replay(user, key, request_hash)
    if replay:
        return replay, False
    movement = record_movement(
        batch,
        type=StockMovement.Type.ADJUSTMENT,
        change=change,
        user=user,
        reason=reason,
        key=key,
        request_hash=request_hash,
    )
    return movement, True

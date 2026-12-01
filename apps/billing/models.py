from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import F, Q, Value
from django.db.models.functions import Round


def money(**kwargs):
    return models.DecimalField(max_digits=18, decimal_places=2, **kwargs)


class InvoiceCounter(models.Model):
    """Last invoice number used by each branch."""

    branch = models.OneToOneField(
        "branches.Branch", on_delete=models.PROTECT, primary_key=True
    )
    last_number = models.PositiveBigIntegerField()


class Invoice(models.Model):
    """A completed sale. Database triggers make invoices and their lines immutable,
    and check at commit that the lines, batches, and movements all agree."""

    number = models.CharField(max_length=40, unique=True)
    branch = models.ForeignKey(
        "branches.Branch", on_delete=models.PROTECT, related_name="invoices"
    )
    cashier = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="invoices"
    )
    customer_name = models.CharField(max_length=150, blank=True)
    customer_phone = models.CharField(max_length=20, blank=True)
    subtotal = money()
    discount = money(default=Decimal("0"))
    tax_rate = models.DecimalField(
        max_digits=5, decimal_places=2, help_text="Percentage applied after the discount."
    )
    tax_amount = money()
    total = money()
    idempotency_key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["cashier", "idempotency_key"], name="invoice_idempotency_unique"
            ),
            models.CheckConstraint(
                condition=Q(discount__gte=0, discount__lte=F("subtotal")),
                name="invoice_discount_valid",
            ),
            models.CheckConstraint(
                condition=Q(tax_rate__gte=0, tax_rate__lte=100),
                name="invoice_tax_rate_valid",
            ),
            models.CheckConstraint(
                condition=Q(
                    tax_amount=Round(
                        (F("subtotal") - F("discount"))
                        * F("tax_rate")
                        * Value(Decimal("0.01")),
                        precision=2,
                    )
                ),
                name="invoice_tax_correct",
            ),
            models.CheckConstraint(
                condition=Q(total=F("subtotal") - F("discount") + F("tax_amount")),
                name="invoice_total_correct",
            ),
        ]
        indexes = [
            models.Index(fields=["branch", "created_at"], name="invoice_branch_date_idx")
        ]

    def __str__(self):
        return self.number


class InvoiceItem(models.Model):
    """One medicine on an invoice, with its name and price at the time of sale."""

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="items")
    medicine = models.ForeignKey(
        "medicines.Medicine", on_delete=models.PROTECT, related_name="invoice_items"
    )
    medicine_name = models.CharField(max_length=200)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    quantity = models.PositiveIntegerField()
    line_total = money()

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["invoice", "medicine"], name="invoice_medicine_unique"
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0, unit_price__gte=0), name="item_values_valid"
            ),
            models.CheckConstraint(
                condition=Q(line_total=F("unit_price") * F("quantity")),
                name="item_total_correct",
            ),
        ]


class InvoiceItemBatch(models.Model):
    """Units of an invoice item taken from one batch, and the movement that took them."""

    item = models.ForeignKey(InvoiceItem, on_delete=models.PROTECT, related_name="batches")
    batch = models.ForeignKey(
        "inventory.Batch", on_delete=models.PROTECT, related_name="sales"
    )
    movement = models.OneToOneField(
        "inventory.StockMovement", on_delete=models.PROTECT, related_name="sale"
    )
    quantity = models.PositiveIntegerField()

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["item", "batch"], name="item_batch_unique"),
            models.CheckConstraint(
                condition=Q(quantity__gt=0), name="item_batch_quantity_positive"
            ),
        ]

from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Upper


class Batch(models.Model):
    """Stock of one medicine, in one branch, sharing one expiry date."""

    branch = models.ForeignKey(
        "branches.Branch", on_delete=models.PROTECT, related_name="batches"
    )
    medicine = models.ForeignKey(
        "medicines.Medicine", on_delete=models.PROTECT, related_name="batches"
    )
    batch_number = models.CharField(max_length=50)
    quantity = models.PositiveIntegerField(default=0)
    expiry_date = models.DateField(help_text="Last day on which the batch may be sold.")
    cost_price = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0"))]
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["expiry_date", "id"]
        verbose_name_plural = "batches"
        constraints = [
            models.UniqueConstraint(
                "branch", "medicine", Upper("batch_number"), name="batch_number_unique"
            ),
            models.CheckConstraint(
                condition=~Q(batch_number=""), name="batch_number_not_empty"
            ),
            models.CheckConstraint(
                condition=Q(quantity__gte=0), name="batch_quantity_not_negative"
            ),
            models.CheckConstraint(
                condition=Q(cost_price__gte=0), name="batch_cost_not_negative"
            ),
        ]
        indexes = [
            models.Index(
                fields=["branch", "medicine", "expiry_date"], name="batch_fefo_idx"
            ),
            models.Index(fields=["medicine", "expiry_date"], name="batch_medicine_idx"),
        ]

    def __str__(self):
        return f"{self.medicine} / {self.batch_number}"

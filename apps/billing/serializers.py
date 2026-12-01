from decimal import Decimal

from drf_spectacular.utils import OpenApiExample, extend_schema_serializer
from rest_framework import serializers

from apps.branches.models import Branch
from apps.branches.serializers import BranchChoiceMixin

from .models import Invoice, InvoiceItem, InvoiceItemBatch

MAX_ITEMS = 100
PHONE = Branch._meta.get_field("phone").validators[0]


class SaleItemSerializer(serializers.Serializer):
    medicine = serializers.IntegerField(
        min_value=1, max_value=2**63 - 1, help_text="Medicine ID."
    )
    quantity = serializers.IntegerField(min_value=1, max_value=1_000_000)


@extend_schema_serializer(
    examples=[
        OpenApiExample(
            "Sale",
            request_only=True,
            value={"customer_name": "Asha", "discount": "1.00", "items": [{"medicine": 1, "quantity": 4}, {"medicine": 2, "quantity": 1}]},
        )
    ]
)
class SaleSerializer(BranchChoiceMixin, serializers.Serializer):
    """Prices, tax, and totals are never taken from the client."""

    branch = serializers.PrimaryKeyRelatedField(
        queryset=Branch.objects.all(),
        required=False,
        help_text="Required for Super Admins. Others can only use their own branch.",
    )
    items = SaleItemSerializer(many=True, allow_empty=False, max_length=MAX_ITEMS)
    discount = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=Decimal("0"), default=Decimal("0.00")
    )
    customer_name = serializers.CharField(max_length=150, default="", allow_blank=True)
    customer_phone = serializers.CharField(
        max_length=20, default="", allow_blank=True, validators=[PHONE]
    )

    def validate_items(self, items):
        ids = [item["medicine"] for item in items]
        duplicates = sorted({pk for pk in ids if ids.count(pk) > 1})
        if duplicates:
            text = ", ".join(map(str, duplicates))
            raise serializers.ValidationError(f"Medicine listed more than once: {text}.")
        return items


class InvoiceItemBatchSerializer(serializers.ModelSerializer):
    batch_number = serializers.CharField(source="batch.batch_number", read_only=True)
    expiry_date = serializers.DateField(source="batch.expiry_date", read_only=True)

    class Meta:
        model = InvoiceItemBatch
        fields = ["batch", "batch_number", "expiry_date", "quantity"]


class InvoiceItemSerializer(serializers.ModelSerializer):
    batches = InvoiceItemBatchSerializer(many=True, read_only=True)

    class Meta:
        model = InvoiceItem
        fields = [
            "id", "medicine", "medicine_name",
            "unit_price", "quantity", "line_total", "batches",
        ]  # fmt: skip


class InvoiceListSerializer(serializers.ModelSerializer):
    cashier_username = serializers.CharField(source="cashier.username", read_only=True)

    class Meta:
        model = Invoice
        fields = [
            "id", "number", "branch", "cashier", "cashier_username",
            "customer_name", "customer_phone",
            "subtotal", "discount", "tax_rate", "tax_amount", "total", "created_at",
        ]  # fmt: skip


class InvoiceSerializer(InvoiceListSerializer):
    items = InvoiceItemSerializer(many=True, read_only=True)

    class Meta(InvoiceListSerializer.Meta):
        fields = [*InvoiceListSerializer.Meta.fields, "items"]

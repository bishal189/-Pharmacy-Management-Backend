from decimal import Decimal

from django.utils import timezone
from rest_framework import serializers

from apps.branches.models import Branch
from apps.medicines.models import Medicine

from .models import Batch, StockMovement

MAX_CHANGE = 1_000_000


class BatchSerializer(serializers.ModelSerializer):
    branch_code = serializers.CharField(source="branch.code", read_only=True)
    medicine_name = serializers.CharField(source="medicine.name", read_only=True)
    is_expired = serializers.SerializerMethodField()

    class Meta:
        model = Batch
        fields = [
            "id", "branch", "branch_code", "medicine", "medicine_name",
            "batch_number", "quantity", "expiry_date", "is_expired",
            "cost_price", "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = fields

    def get_is_expired(self, batch) -> bool:
        return batch.expiry_date < timezone.localdate()


class StockMovementSerializer(serializers.ModelSerializer):
    branch = serializers.IntegerField(source="batch.branch_id", read_only=True)
    medicine = serializers.IntegerField(source="batch.medicine_id", read_only=True)
    medicine_name = serializers.CharField(source="batch.medicine.name", read_only=True)
    batch_number = serializers.CharField(source="batch.batch_number", read_only=True)
    username = serializers.CharField(source="user.username", read_only=True)

    class Meta:
        model = StockMovement
        fields = [
            "id", "type", "change", "balance_after", "reason",
            "batch", "batch_number", "branch", "medicine", "medicine_name",
            "user", "username", "created_at",
        ]  # fmt: skip
        read_only_fields = fields


class StockInSerializer(serializers.Serializer):
    branch = serializers.PrimaryKeyRelatedField(
        queryset=Branch.objects.all(),
        required=False,
        help_text="Required for Super Admins. Others can only use their own branch.",
    )
    medicine = serializers.PrimaryKeyRelatedField(queryset=Medicine.objects.all())
    batch_number = serializers.CharField(max_length=50)
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_CHANGE)
    expiry_date = serializers.DateField()
    cost_price = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0")
    )
    reason = serializers.CharField(max_length=255, default="", allow_blank=True)

    def get_fields(self):
        fields = super().get_fields()
        user = getattr(self.context.get("request"), "user", None)
        # Another branch's ID looks nonexistent.
        if user and user.is_authenticated and not user.is_super_admin:
            fields["branch"].queryset = Branch.objects.filter(pk=user.branch_id)
        return fields

    def validate(self, attrs):
        user = self.context["request"].user
        if "branch" not in attrs:
            if user.is_super_admin:
                raise serializers.ValidationError({"branch": ["This field is required."]})
            attrs["branch"] = user.branch
        return attrs


class AdjustStockSerializer(serializers.Serializer):
    change = serializers.IntegerField(
        min_value=-MAX_CHANGE,
        max_value=MAX_CHANGE,
        help_text="Units to add, or to remove if negative.",
    )
    reason = serializers.CharField(max_length=255)

    def validate_change(self, value):
        if value == 0:
            raise serializers.ValidationError("The change cannot be zero.")
        return value


class LowStockQuerySerializer(serializers.Serializer):
    branch = serializers.CharField(
        required=False, help_text="Branch ID. Required for Super Admins."
    )
    threshold = serializers.IntegerField(
        min_value=0, max_value=MAX_CHANGE, default=10, help_text="Highest quantity listed."
    )


class ExpiringQuerySerializer(serializers.Serializer):
    branch = serializers.CharField(required=False, help_text="Branch ID.")
    days = serializers.IntegerField(
        min_value=0, max_value=3650, default=30, help_text="Days ahead to look."
    )

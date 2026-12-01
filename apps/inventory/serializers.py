from django.utils import timezone
from rest_framework import serializers

from .models import Batch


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

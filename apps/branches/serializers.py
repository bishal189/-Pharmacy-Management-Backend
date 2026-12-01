from rest_framework import serializers
from rest_framework.validators import UniqueValidator

from .models import Branch


class BranchSerializer(serializers.ModelSerializer):
    class CodeField(serializers.CharField):
        def to_internal_value(self, data):
            # Normalize first, so "dt-1" and "DT-1" count as the same code.
            return super().to_internal_value(data).upper()

    code = CodeField(
        max_length=20,
        validators=[
            *(v for v in Branch._meta.get_field("code").validators if hasattr(v, "regex")),
            UniqueValidator(Branch.objects.all()),
        ],
    )

    class Meta:
        model = Branch
        fields = [
            "id", "code", "name", "address", "phone",
            "is_active", "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = ["created_at", "updated_at"]

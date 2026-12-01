from drf_spectacular.utils import OpenApiExample, extend_schema_serializer
from rest_framework import serializers
from rest_framework.validators import UniqueValidator

from .models import Branch


@extend_schema_serializer(
    examples=[
        OpenApiExample(
            "Branch",
            request_only=True,
            value={"code": "KTM", "name": "Kathmandu", "phone": "+977 1-4000000"},
        )
    ]
)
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


class BranchChoiceMixin:
    """For serializers with an optional `branch`, which defaults to the user's own."""

    def get_fields(self):
        fields = super().get_fields()
        user = getattr(self.context.get("request"), "user", None)
        # Another branch's ID looks nonexistent.
        if user and user.is_authenticated and not user.is_super_admin:
            fields["branch"].queryset = Branch.objects.filter(pk=user.branch_id)
        return fields

    def validate(self, attrs):
        attrs = super().validate(attrs)
        user = self.context["request"].user
        if "branch" not in attrs:
            if user.is_super_admin:
                raise serializers.ValidationError({"branch": ["This field is required."]})
            attrs["branch"] = user.branch
        return attrs

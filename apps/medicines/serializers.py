from drf_spectacular.utils import OpenApiExample, extend_schema_serializer
from rest_framework import serializers
from rest_framework.validators import UniqueValidator

from .models import Category, Medicine


@extend_schema_serializer(
    examples=[
        OpenApiExample(
            "Category",
            request_only=True,
            value={"name": "Painkillers"},
        )
    ]
)
class CategorySerializer(serializers.ModelSerializer):
    name = serializers.CharField(
        max_length=100,
        validators=[UniqueValidator(Category.objects.all(), lookup="iexact")],
    )

    class Meta:
        model = Category
        fields = ["id", "name", "created_at"]
        read_only_fields = ["created_at"]


@extend_schema_serializer(
    examples=[
        OpenApiExample(
            "Medicine",
            request_only=True,
            value={"name": "Paracetamol 500mg", "category": 1, "price": "2.50"},
        )
    ]
)
class MedicineSerializer(serializers.ModelSerializer):
    name = serializers.CharField(
        max_length=200,
        validators=[UniqueValidator(Medicine.objects.all(), lookup="iexact")],
    )
    category_name = serializers.CharField(source="category.name", read_only=True)
    quantity = serializers.IntegerField(
        read_only=True, help_text="Unexpired stock in the selected branch(es)."
    )
    expired_quantity = serializers.IntegerField(read_only=True)
    expiry_date = serializers.DateField(
        read_only=True,
        allow_null=True,
        help_text="Nearest expiry date among unexpired batches in stock.",
    )

    class Meta:
        model = Medicine
        fields = [
            "id", "name", "category", "category_name", "description", "price",
            "quantity", "expired_quantity", "expiry_date",
            "is_active", "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = ["created_at", "updated_at"]

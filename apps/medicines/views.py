from django.db import transaction
from django.db.models import DateField, IntegerField, Min, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import viewsets
from rest_framework.filters import OrderingFilter, SearchFilter

from apps.accounts.models import Role
from apps.accounts.permissions import IsAnyRole, IsBranchAdminOrAbove
from apps.branches.scoping import requested_branch_id
from apps.inventory.models import Batch

from .filters import MedicineFilter
from .models import Category, Medicine
from .serializers import CategorySerializer, MedicineSerializer


class CatalogPermissionMixin:
    """Every role reads the catalog; Branch Admins and Super Admins change it."""

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAnyRole()]
        return [IsBranchAdminOrAbove()]


class LockedUpdateMixin:
    """Load the row under lock, so concurrent edits cannot overwrite each other."""

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action in ("update", "partial_update", "destroy"):
            queryset = queryset.select_for_update(of=("self",))
        return queryset


class CategoryViewSet(CatalogPermissionMixin, LockedUpdateMixin, viewsets.ModelViewSet):
    """Medicine categories. A category in use cannot be deleted (409)."""

    queryset = Category.objects.order_by("name", "id")
    serializer_class = CategorySerializer
    filter_backends = [SearchFilter]
    search_fields = ["name"]


BRANCH_PARAMETER = OpenApiParameter(
    "branch",
    OpenApiTypes.INT,
    description="Branch used for stock figures. Super Admins see the total of all "
    "branches if it is omitted; other users always see their own branch.",
)


@extend_schema_view(
    list=extend_schema(parameters=[BRANCH_PARAMETER]),
    retrieve=extend_schema(parameters=[BRANCH_PARAMETER]),
)
class MedicineViewSet(CatalogPermissionMixin, LockedUpdateMixin, viewsets.ModelViewSet):
    """Shared medicine catalog, with stock figures for the user's branch.

    Deleting deactivates the medicine, to preserve its history. Inactive medicines
    are hidden from Staff, and from lists unless `is_active` is given.
    """

    queryset = Medicine.objects.select_related("category").order_by("name", "id")
    serializer_class = MedicineSerializer
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = MedicineFilter
    search_fields = ["name", "category__name"]
    ordering_fields = ["name", "price", "quantity", "expiry_date"]

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not user.is_authenticated:
            return queryset.none()

        default_list = self.action == "list" and not self.request.query_params.get("is_active")
        if user.role == Role.STAFF or default_list:
            queryset = queryset.filter(is_active=True)

        batches = Batch.objects.filter(medicine=OuterRef("pk"), quantity__gt=0)
        branch_id = requested_branch_id(self.request)
        if branch_id is not None:
            batches = batches.filter(branch_id=branch_id)

        # Subqueries rather than joins, so the totals cannot be multiplied.
        today = timezone.localdate()

        def aggregate(batch_queryset, expression, output_field):
            rows = batch_queryset.order_by().values("medicine").annotate(v=expression)
            return Subquery(rows.values("v"), output_field=output_field)

        def total(batch_queryset):
            value = aggregate(batch_queryset, Sum("quantity"), IntegerField())
            return Coalesce(value, Value(0))

        valid = batches.filter(expiry_date__gte=today)
        return queryset.annotate(
            quantity=total(valid),
            expired_quantity=total(batches.filter(expiry_date__lt=today)),
            expiry_date=aggregate(valid, Min("expiry_date"), DateField()),
        )

    def perform_create(self, serializer):
        medicine = serializer.save()
        # A new medicine has no batches yet.
        medicine.quantity = medicine.expired_quantity = 0
        medicine.expiry_date = None

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])

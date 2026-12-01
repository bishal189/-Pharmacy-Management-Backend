from datetime import timedelta

from django.db.models import Exists, OuterRef
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import generics, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsAnyRole, IsBranchAdminOrAbove
from apps.branches.scoping import BranchScopedMixin, requested_branch_id
from apps.common.idempotency import IDEMPOTENCY_HEADER, get_idempotency_key
from apps.medicines.models import Medicine
from apps.medicines.queries import with_stock
from apps.medicines.serializers import MedicineSerializer

from . import services
from .filters import BatchFilter, StockMovementFilter
from .models import Batch, StockMovement
from .serializers import (
    AdjustStockSerializer,
    BatchSerializer,
    ExpiringQuerySerializer,
    LowStockQuerySerializer,
    StockInSerializer,
    StockMovementSerializer,
)


def movement_response(movement, created):
    """201 for a new movement, or 200 when a retry returns the original."""
    return Response(
        StockMovementSerializer(movement).data,
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


MOVEMENT_RESPONSES = {
    201: OpenApiResponse(StockMovementSerializer, "Created"),
    200: OpenApiResponse(StockMovementSerializer, "Retry: the original result"),
}


class BatchViewSet(BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    """Batches in the user's branch, earliest expiry first."""

    queryset = Batch.objects.select_related("branch", "medicine").order_by(
        "expiry_date", "id"
    )
    serializer_class = BatchSerializer
    permission_classes = [IsAnyRole]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = BatchFilter
    search_fields = ["batch_number", "medicine__name"]
    ordering_fields = ["expiry_date", "quantity"]

    @extend_schema(
        request=AdjustStockSerializer,
        responses=MOVEMENT_RESPONSES,
        parameters=[IDEMPOTENCY_HEADER],
    )
    @action(detail=True, methods=["post"], permission_classes=[IsBranchAdminOrAbove])
    def adjust(self, request, pk=None):
        """Correct the quantity, for example after a stock count or damage."""
        batch = self.get_object()
        key = get_idempotency_key(request)
        serializer = AdjustStockSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = services.adjust_stock(
            user=request.user, batch=batch, key=key, **serializer.validated_data
        )
        return movement_response(*result)


class StockInView(APIView):
    """Receive stock into a new or existing batch."""

    permission_classes = [IsBranchAdminOrAbove]

    @extend_schema(
        request=StockInSerializer,
        responses=MOVEMENT_RESPONSES,
        parameters=[IDEMPOTENCY_HEADER],
    )
    def post(self, request):
        key = get_idempotency_key(request)
        serializer = StockInSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        result = services.stock_in(
            user=request.user, key=key, **serializer.validated_data
        )
        return movement_response(*result)


class StockMovementViewSet(BranchScopedMixin, viewsets.ReadOnlyModelViewSet):
    """History of every stock change, newest first."""

    queryset = StockMovement.objects.select_related("batch__medicine", "user").order_by(
        "-id"
    )
    serializer_class = StockMovementSerializer
    permission_classes = [IsBranchAdminOrAbove]
    branch_field = "batch__branch_id"
    filter_backends = [DjangoFilterBackend]
    filterset_class = StockMovementFilter


class ReportView(generics.ListAPIView):
    permission_classes = [IsAnyRole]
    filter_backends = []
    query_serializer_class = None

    def get_params(self):
        serializer = self.query_serializer_class(data=self.request.query_params)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data


@extend_schema(parameters=[LowStockQuerySerializer])
class LowStockView(ReportView):
    """Active medicines the branch has stocked, with sellable stock at or below a threshold."""

    queryset = Medicine.objects.none()
    serializer_class = MedicineSerializer
    query_serializer_class = LowStockQuerySerializer

    def get_queryset(self):
        params = self.get_params()
        branch_id = requested_branch_id(self.request)
        if branch_id is None:
            # A total over all branches would hide a shortage in one of them.
            raise ValidationError({"branch": ["This parameter is required."]})
        stocked = Batch.objects.filter(medicine=OuterRef("pk"), branch_id=branch_id)
        medicines = Medicine.objects.select_related("category").filter(
            Exists(stocked), is_active=True
        )
        return (
            with_stock(medicines, branch_id)
            .filter(quantity__lte=params["threshold"])
            .order_by("quantity", "name", "id")
        )


@extend_schema(parameters=[ExpiringQuerySerializer])
class ExpiringSoonView(ReportView):
    """Unexpired batches in stock that expire within the given number of days."""

    queryset = Batch.objects.none()
    serializer_class = BatchSerializer
    query_serializer_class = ExpiringQuerySerializer

    def get_queryset(self):
        params = self.get_params()
        branch_id = requested_branch_id(self.request)
        today = timezone.localdate()
        batches = Batch.objects.select_related("branch", "medicine").filter(
            quantity__gt=0,
            expiry_date__range=(today, today + timedelta(days=params["days"])),
        )
        if branch_id is not None:
            batches = batches.filter(branch_id=branch_id)
        return batches.order_by("expiry_date", "id")

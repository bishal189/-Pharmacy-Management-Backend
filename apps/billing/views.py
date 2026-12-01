from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.response import Response

from apps.accounts.permissions import IsAnyRole
from apps.branches.scoping import BranchScopedMixin
from apps.common.idempotency import IDEMPOTENCY_HEADER, get_idempotency_key

from . import services
from .filters import InvoiceFilter
from .models import Invoice
from .serializers import InvoiceListSerializer, InvoiceSerializer, SaleSerializer


class InvoiceViewSet(
    BranchScopedMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Sales in the user's branch, newest first. Invoices cannot be edited or deleted."""

    queryset = Invoice.objects.select_related("cashier").order_by("-id")
    permission_classes = [IsAnyRole]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = InvoiceFilter
    search_fields = ["number", "customer_name", "customer_phone"]
    ordering_fields = ["created_at", "total"]

    def get_serializer_class(self):
        return InvoiceListSerializer if self.action == "list" else InvoiceSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action != "list":
            queryset = queryset.prefetch_related("items__batches__batch")
        return queryset

    @extend_schema(
        request=SaleSerializer,
        responses={
    201: OpenApiResponse(InvoiceSerializer, "Created"),
    200: OpenApiResponse(InvoiceSerializer, "Retry: the original result"),
},
        parameters=[IDEMPOTENCY_HEADER],
    )
    def create(self, request):
        """Create a sale and deduct its stock, earliest expiry first."""
        key = get_idempotency_key(request)
        serializer = SaleSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        invoice, created = services.create_sale(
            user=request.user, key=key, **serializer.validated_data
        )
        # Read back from the database, so a retry returns exactly the same body.
        invoice = self.get_queryset().get(pk=invoice.pk)
        return Response(
            InvoiceSerializer(invoice).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

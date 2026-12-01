from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import viewsets
from rest_framework.filters import OrderingFilter, SearchFilter

from apps.accounts.permissions import IsAnyRole
from apps.branches.scoping import BranchScopedMixin

from .filters import BatchFilter
from .models import Batch
from .serializers import BatchSerializer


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

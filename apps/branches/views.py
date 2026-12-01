from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import viewsets
from rest_framework.filters import SearchFilter

from apps.accounts.permissions import IsAnyRole, IsSuperAdmin

from .models import Branch
from .scoping import BranchScopedMixin
from .serializers import BranchSerializer


class BranchViewSet(BranchScopedMixin, viewsets.ModelViewSet):
    """Super Admins manage every branch; other users can only view their own.

    Deleting deactivates the branch, which blocks its users but keeps its history.
    """

    queryset = Branch.objects.order_by("code")
    serializer_class = BranchSerializer
    branch_field = "id"
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_fields = ["is_active"]
    search_fields = ["code", "name"]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAnyRole()]
        return [IsSuperAdmin()]

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])

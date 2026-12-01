from django.db import transaction
from django.db.models import Q
from drf_spectacular.utils import OpenApiExample, OpenApiResponse, extend_schema
from rest_framework import status, viewsets
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.filters import SearchFilter
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import (
    TokenBlacklistView,
    TokenObtainPairView,
    TokenRefreshView,
)
from django_filters.rest_framework import DjangoFilterBackend

from apps.branches.scoping import BranchScopedMixin

from .filters import UserFilter
from .models import Role, User
from .permissions import IsBranchAdminOrAbove
from .serializers import (
    ChangePasswordSerializer,
    MeSerializer,
    RefreshSerializer,
    UserSerializer,
)


@extend_schema(
    examples=[
        OpenApiExample(
            "Login",
            value={"username": "admin", "password": "your-password"},
            request_only=True,
        )
    ]
)
class LoginView(TokenObtainPairView):
    """Exchange a username and password for access and refresh tokens."""

    throttle_scope = "login"


class RefreshView(TokenRefreshView):
    """Get new tokens. The refresh token that was sent stops working."""

    serializer_class = RefreshSerializer


class LogoutView(TokenBlacklistView):
    """Revoke a refresh token."""

    @extend_schema(responses={200: OpenApiResponse(description="Logged out")})
    def post(self, request, *args, **kwargs):
        return super().post(request, *args, **kwargs)


class MeView(APIView):
    """The current user, with role and branch."""

    permission_classes = [IsAuthenticated]

    @extend_schema(responses=MeSerializer)
    def get(self, request):
        return Response(MeSerializer(request.user).data)


class ChangePasswordView(APIView):
    """Changing the password also invalidates every token issued before it."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=ChangePasswordSerializer,
        responses={204: OpenApiResponse(description="Password changed")},
    )
    def post(self, request):
        serializer = ChangePasswordSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        request.user.set_password(serializer.validated_data["new_password"])
        request.user.save(update_fields=["password"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class UserViewSet(BranchScopedMixin, viewsets.ModelViewSet):
    """Super Admins manage all users; Branch Admins manage Staff in their own branch.

    Deleting deactivates the user, to preserve history.
    """

    queryset = User.objects.order_by("id")
    serializer_class = UserSerializer
    permission_classes = [IsBranchAdminOrAbove]
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = UserFilter
    search_fields = ["username", "email", "first_name", "last_name"]

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not (user.is_authenticated and user.is_super_admin):
            queryset = queryset.filter(role=Role.STAFF)
        if self.action in ("update", "partial_update", "destroy"):
            # Lock the target, so a concurrent role or branch change is not overwritten.
            queryset = queryset.select_for_update(of=("self",))
        return queryset

    def _lock_actor(self):
        """Recheck the requester under lock, in case their access just changed.

        Super Admins also lock each other, so two cannot remove one another at once.
        """
        user = self.request.user
        condition = Q(pk=user.pk)
        if user.is_super_admin:
            condition |= Q(role=Role.SUPER_ADMIN, is_active=True)
        locked = {
            u.pk: u
            for u in User.objects.select_for_update().filter(condition).order_by("pk")
        }
        current = locked.get(user.pk)
        if current is None or not current.is_active or (
            (current.role, current.branch_id) != (user.role, user.branch_id)
        ):
            raise PermissionDenied()

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        self._lock_actor()
        return super().create(request, *args, **kwargs)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        # Lock before loading the user, so validation sees current data.
        self._lock_actor()
        return super().update(request, *args, **kwargs)

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        self._lock_actor()
        return super().destroy(request, *args, **kwargs)

    def perform_destroy(self, instance):
        if instance.pk == self.request.user.pk:
            raise ValidationError("You cannot deactivate your own account.")
        instance.is_active = False
        instance.save(update_fields=["is_active"])

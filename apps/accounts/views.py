from django.db import transaction
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status, viewsets
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView
from django_filters.rest_framework import DjangoFilterBackend

from .models import Role, User
from .permissions import IsAnyRole, IsSuperAdmin
from .serializers import (
    ChangePasswordSerializer,
    MeSerializer,
    RefreshSerializer,
    UserSerializer,
)


class LoginView(TokenObtainPairView):
    throttle_scope = "login"


class RefreshView(TokenRefreshView):
    serializer_class = RefreshSerializer


class MeView(APIView):
    permission_classes = [IsAnyRole]

    @extend_schema(responses=MeSerializer)
    def get(self, request):
        return Response(MeSerializer(request.user).data)


class ChangePasswordView(APIView):
    """Changing the password also invalidates every token issued before it."""

    permission_classes = [IsAnyRole]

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


class UserViewSet(viewsets.ModelViewSet):
    """Account management. Deleting deactivates the user, to preserve history."""

    queryset = User.objects.order_by("id")
    serializer_class = UserSerializer
    permission_classes = [IsSuperAdmin]
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_fields = ["role", "is_active"]
    search_fields = ["username", "email", "first_name", "last_name"]

    def _lock_super_admins(self):
        """Serialize changes, so two Super Admins cannot remove each other at once."""
        active = list(
            User.objects.select_for_update()
            .filter(role=Role.SUPER_ADMIN, is_active=True)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        if self.request.user.pk not in active:
            raise PermissionDenied()

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        # Lock before loading the user, so validation sees current data.
        self._lock_super_admins()
        return super().update(request, *args, **kwargs)

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        self._lock_super_admins()
        return super().destroy(request, *args, **kwargs)

    def perform_destroy(self, instance):
        if instance.pk == self.request.user.pk:
            raise ValidationError({"detail": "You cannot deactivate your own account."})
        instance.is_active = False
        instance.save(update_fields=["is_active"])

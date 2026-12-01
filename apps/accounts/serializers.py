from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.crypto import constant_time_compare
from drf_spectacular.utils import OpenApiExample, extend_schema_serializer
from rest_framework import serializers
from rest_framework_simplejwt.exceptions import InvalidToken
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.utils import get_md5_hash_password

from apps.branches.models import Branch

from .models import Role, User


def check_password_strength(password, user, field):
    try:
        validate_password(password, user)
    except DjangoValidationError as exc:
        raise serializers.ValidationError({field: exc.messages}) from exc


class RefreshSerializer(TokenRefreshSerializer):
    """simplejwt checks the password fingerprint on access tokens only; check it here too."""

    def validate(self, attrs):
        token = self.token_class(attrs["refresh"])
        user = User.objects.filter(
            pk=token.payload.get(jwt_settings.USER_ID_CLAIM)
        ).first()
        claim = token.payload.get(jwt_settings.REVOKE_TOKEN_CLAIM) or ""
        if user is None or not constant_time_compare(
            claim, get_md5_hash_password(user.password)
        ):
            raise InvalidToken("Token is no longer valid.")
        return super().validate(attrs)


@extend_schema_serializer(
    examples=[
        OpenApiExample(
            "Staff user",
            request_only=True,
            value={"username": "sita", "password": "Str0ng-Pass-2026", "role": "STAFF", "branch": 1},
        )
    ]
)
class UserSerializer(serializers.ModelSerializer):
    """Account management by Super Admins, and by Branch Admins for their own Staff."""

    password = serializers.CharField(
        write_only=True, required=False, trim_whitespace=False, max_length=128
    )

    class Meta:
        model = User
        fields = [
            "id", "username", "email", "first_name", "last_name",
            "role", "branch", "is_active", "password", "date_joined", "last_login",
        ]  # fmt: skip
        read_only_fields = ["date_joined", "last_login"]

    def validate(self, attrs):
        user = self.instance
        password = attrs.get("password")
        self._validate_role_and_branch(attrs)

        if user is None:
            if password is None:
                raise serializers.ValidationError({"password": ["This field is required."]})
        elif user.pk == self.context["request"].user.pk:
            for field in ("role", "is_active"):
                if field in attrs and attrs[field] != getattr(user, field):
                    raise serializers.ValidationError(
                        {field: ["You cannot change this on your own account."]}
                    )
            if password is not None:
                raise serializers.ValidationError(
                    {"password": ["Use the change-password endpoint for your own account."]}
                )

        if password is not None:
            # Check against the resulting profile, so a password cannot match the username.
            profile = {
                f: attrs.get(f, getattr(user, f, ""))
                for f in ("username", "email", "first_name", "last_name")
            }
            check_password_strength(password, User(**profile), "password")
        return attrs

    def get_fields(self):
        fields = super().get_fields()
        actor = getattr(self.context.get("request"), "user", None)
        # Another branch's ID looks nonexistent to a Branch Admin.
        if actor and actor.is_authenticated and not actor.is_super_admin:
            fields["branch"].queryset = Branch.objects.filter(pk=actor.branch_id)
        return fields

    def validate_branch(self, branch):
        unchanged = self.instance and branch and branch.pk == self.instance.branch_id
        if branch and not branch.is_active and not unchanged:
            raise serializers.ValidationError("This branch is inactive.")
        return branch

    def _validate_role_and_branch(self, attrs):
        actor = self.context["request"].user
        user = self.instance

        if not actor.is_super_admin:
            if attrs.get("role", Role.STAFF) != Role.STAFF:
                raise serializers.ValidationError(
                    {"role": ["You can only manage Staff users."]}
                )
            if user is None:
                attrs.setdefault("branch", actor.branch)
            if "branch" in attrs and attrs["branch"] is None:
                raise serializers.ValidationError({"branch": ["This field is required."]})
            return

        role = attrs.get("role", user.role if user else Role.STAFF)
        if role == Role.SUPER_ADMIN:
            if attrs.get("branch"):
                raise serializers.ValidationError(
                    {"branch": ["A Super Admin cannot be assigned to a branch."]}
                )
            attrs["branch"] = None
        elif not attrs.get("branch", user.branch if user else None):
            raise serializers.ValidationError(
                {"branch": ["Branch Admin and Staff users need a branch."]}
            )

    def create(self, validated_data):
        return User.objects.create_user(**validated_data)

    def update(self, instance, validated_data):
        password = validated_data.pop("password", None)
        if password is not None:
            instance.set_password(password)
        return super().update(instance, validated_data)


class BranchSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = Branch
        fields = ["id", "code", "name", "is_active"]


class MeSerializer(serializers.ModelSerializer):
    branch = BranchSummarySerializer(read_only=True, allow_null=True)

    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name", "role", "branch"]
        read_only_fields = fields


class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField(write_only=True, trim_whitespace=False)
    new_password = serializers.CharField(
        write_only=True, trim_whitespace=False, max_length=128
    )

    def validate(self, attrs):
        user = self.context["request"].user
        if not user.check_password(attrs["old_password"]):
            raise serializers.ValidationError({"old_password": ["Incorrect password."]})
        check_password_strength(attrs["new_password"], user, "new_password")
        return attrs

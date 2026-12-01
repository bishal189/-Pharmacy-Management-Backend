from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.crypto import constant_time_compare
from rest_framework import serializers
from rest_framework_simplejwt.exceptions import InvalidToken
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.utils import get_md5_hash_password

from .models import User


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


class UserSerializer(serializers.ModelSerializer):
    """Used by Super Admins to manage accounts."""

    password = serializers.CharField(
        write_only=True, required=False, trim_whitespace=False, max_length=128
    )

    class Meta:
        model = User
        fields = [
            "id", "username", "email", "first_name", "last_name",
            "role", "is_active", "password", "date_joined", "last_login",
        ]  # fmt: skip
        read_only_fields = ["date_joined", "last_login"]

    def validate(self, attrs):
        user = self.instance
        password = attrs.get("password")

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

    def create(self, validated_data):
        return User.objects.create_user(**validated_data)

    def update(self, instance, validated_data):
        password = validated_data.pop("password", None)
        if password is not None:
            instance.set_password(password)
        return super().update(instance, validated_data)


class MeSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name", "role"]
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

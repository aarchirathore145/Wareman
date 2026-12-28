"""Request validation and response shapes for the accounts API.

Input and output serializers are deliberately separate classes: an input
serializer describes exactly what a client may send for one operation, so a
field such as ``is_active`` can never be mass-assigned through ``create``.
"""

from __future__ import annotations

from typing import Any

from django.db import transaction
from rest_framework import serializers
from rest_framework_simplejwt.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.utils import get_md5_hash_password

from accounts.email import normalize_email
from accounts.models import AuthSession, User
from accounts.roles import Capability, Role
from accounts.sessions import SESSION_CLAIM, session_id, session_is_live, sign_in
from accounts.validators import validate_username


class UserSerializer(serializers.ModelSerializer):
    """Read model used by the admin user-management screens."""

    role_label = serializers.CharField(source="get_role_display", read_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "username",
            "first_name",
            "last_name",
            "role",
            "role_label",
            "is_active",
            "last_login",
            "date_joined",
        ]
        read_only_fields = fields


class CurrentUserSerializer(serializers.ModelSerializer):
    """The logged-in user, including the capabilities the UI gates on."""

    capabilities = serializers.SerializerMethodField()
    role_label = serializers.CharField(source="get_role_display", read_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "username",
            "first_name",
            "last_name",
            "role",
            "role_label",
            "capabilities",
        ]
        read_only_fields = fields

    def get_capabilities(self, user: User) -> list[Capability]:
        return sorted(user.capabilities)


class UserCreateSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    username = serializers.RegexField(
        validate_username.regex.pattern,
        error_messages={"invalid": validate_username.message},
    )
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    role = serializers.ChoiceField(choices=Role.choices)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True)


class UserUpdateSerializer(serializers.Serializer):
    """PATCH payload. Every field is optional; omitted fields are left unchanged."""

    role = serializers.ChoiceField(choices=Role.choices, required=False)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    is_active = serializers.BooleanField(required=False)


class SetPasswordSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        result = sign_in(
            self.context["request"],
            email=normalize_email(attrs["email"]),
            password=attrs["password"],
        )
        if result is None:
            raise AuthenticationFailed(
                "No active account found with the given credentials", "no_active_account"
            )
        user, refresh = result
        return {
            "user": CurrentUserSerializer(user).data,
            "session_id": refresh[SESSION_CLAIM],
            "refresh": str(refresh),
            "access": str(refresh.access_token),
        }


class SessionRefreshSerializer(TokenRefreshSerializer):
    @transaction.atomic
    def validate(self, attrs: dict[str, Any]) -> dict[str, str]:
        refresh = self.token_class(attrs["refresh"])
        user_id = (
            AuthSession.objects.filter(pk=session_id(refresh))
            .values_list("user_id", flat=True)
            .first()
        )
        expired = AuthenticationFailed("This session has ended. Sign in again.", "session_revoked")
        if user_id is None or str(user_id) != str(refresh.payload.get(api_settings.USER_ID_CLAIM)):
            raise expired
        user = User.objects.select_for_update().get(pk=user_id)
        if not user.is_active or not session_is_live(user, refresh):
            raise expired
        if api_settings.CHECK_REVOKE_TOKEN and (
            refresh.payload.get(api_settings.REVOKE_TOKEN_CLAIM)
            != get_md5_hash_password(user.password)
        ):
            raise expired
        # The parent rechecks the blacklist after the lock, then rotates the token.
        return super().validate(attrs)


class TokenPairResponseSerializer(serializers.Serializer):
    """Documentation-only: describes the login response for the OpenAPI schema."""

    access = serializers.CharField()
    refresh = serializers.CharField()
    session_id = serializers.UUIDField()
    user = CurrentUserSerializer()


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class ErrorDetailsSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    reference = serializers.UUIDField(required=False)
    fields = serializers.DictField(
        child=serializers.ListField(child=serializers.CharField()), required=False
    )


class ApiErrorSerializer(serializers.Serializer):
    """OpenAPI representation of the shared DRF error envelope."""

    error = ErrorDetailsSerializer()

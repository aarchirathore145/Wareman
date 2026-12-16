from __future__ import annotations

from typing import ClassVar

from django.db.models import Q, QuerySet
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.generics import RetrieveAPIView
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from accounts import services
from accounts.models import User
from accounts.roles import Capability
from accounts.serializers import (
    ApiErrorSerializer,
    CurrentUserSerializer,
    LoginSerializer,
    LogoutSerializer,
    SessionRefreshSerializer,
    SetPasswordSerializer,
    TokenPairResponseSerializer,
    UserCreateSerializer,
    UserSerializer,
    UserUpdateSerializer,
)
from accounts.sessions import sign_out

# --------------------------------------------------------------------------- #
# Authentication
# --------------------------------------------------------------------------- #


@extend_schema(
    responses={
        200: TokenPairResponseSerializer,
        400: ApiErrorSerializer,
        401: ApiErrorSerializer,
        429: ApiErrorSerializer,
    },
    tags=["auth"],
)
@method_decorator(never_cache, name="dispatch")
class LoginView(TokenObtainPairView):
    """Exchange email and password for a session. Rate limited per client IP."""

    serializer_class = LoginSerializer
    sensitive_account_data = True
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"


@extend_schema(
    responses={200: SessionRefreshSerializer, 400: ApiErrorSerializer, 401: ApiErrorSerializer},
    tags=["auth"],
)
@method_decorator(never_cache, name="dispatch")
class SessionRefreshView(TokenRefreshView):
    serializer_class = SessionRefreshSerializer
    sensitive_account_data = True


@extend_schema(
    request=LogoutSerializer, responses={204: None, 400: ApiErrorSerializer}, tags=["auth"]
)
class LogoutView(APIView):
    """Close the session named by the signed refresh credential.

    Logout works even when the access token has expired. Repeating it returns 204.
    """

    authentication_classes: ClassVar[list] = []
    permission_classes = [AllowAny]
    sensitive_account_data = True

    def post(self, request: Request) -> Response:
        serializer = LogoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        sign_out(serializer.validated_data["refresh"])
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(responses={200: CurrentUserSerializer, 401: ApiErrorSerializer}, tags=["auth"])
@method_decorator(never_cache, name="dispatch")
class CurrentUserView(RetrieveAPIView):
    serializer_class = CurrentUserSerializer
    sensitive_account_data = True

    def get_object(self) -> User:
        return self.request.user


# --------------------------------------------------------------------------- #
# User administration (admin only)
# --------------------------------------------------------------------------- #


@extend_schema_view(
    list=extend_schema(
        parameters=[
            OpenApiParameter(
                "search", OpenApiTypes.STR, description="Match email, username or name"
            ),
            OpenApiParameter("role", OpenApiTypes.STR),
            OpenApiParameter("is_active", OpenApiTypes.BOOL),
        ]
    ),
    create=extend_schema(
        request=UserCreateSerializer,
        responses={
            201: UserSerializer,
            400: ApiErrorSerializer,
            401: ApiErrorSerializer,
            403: ApiErrorSerializer,
        },
    ),
    partial_update=extend_schema(
        request=UserUpdateSerializer,
        responses={
            200: UserSerializer,
            400: ApiErrorSerializer,
            401: ApiErrorSerializer,
            403: ApiErrorSerializer,
            404: ApiErrorSerializer,
            409: ApiErrorSerializer,
        },
    ),
)
@extend_schema(tags=["users"])
class UserViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    """Create users, change roles, reset passwords and remove/restore access.

    There is intentionally no DELETE: "removing access" deactivates the account,
    which keeps the audit trail (who loaded/unloaded what) intact.
    """

    required_capability = Capability.MANAGE_USERS
    sensitive_account_data = True
    http_method_names = ["get", "post", "patch", "head", "options"]
    serializer_class = UserSerializer

    def get_queryset(self) -> QuerySet[User]:
        queryset = User.objects.order_by("username")
        params = self.request.query_params
        if search := params.get("search", "").strip():
            queryset = queryset.filter(
                Q(username__icontains=search)
                | Q(email__icontains=search)
                | Q(first_name__icontains=search)
                | Q(last_name__icontains=search)
            )
        if role := params.get("role"):
            queryset = queryset.filter(role=role)
        if (is_active := params.get("is_active")) in {"true", "false"}:
            queryset = queryset.filter(is_active=is_active == "true")
        return queryset

    def create(self, request: Request) -> Response:
        payload = UserCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        user = services.create_user(request.user, **payload.validated_data)
        return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)

    def partial_update(self, request: Request, pk: str | None = None) -> Response:
        user = self.get_object()
        payload = UserUpdateSerializer(data=request.data, partial=True)
        payload.is_valid(raise_exception=True)
        user = services.update_user(request.user, user, **payload.validated_data)
        return Response(UserSerializer(user).data)

    @extend_schema(request=SetPasswordSerializer, responses={204: None})
    @action(detail=True, methods=["post"], url_path="set-password")
    def set_password(self, request: Request, pk: str | None = None) -> Response:
        """Set a new password and sign the user out of every session."""
        user = self.get_object()
        payload = SetPasswordSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        services.set_user_password(request.user, user, payload.validated_data["password"])
        return Response(status=status.HTTP_204_NO_CONTENT)

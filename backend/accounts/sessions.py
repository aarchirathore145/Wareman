"""Server-side session lifecycle for the existing SimpleJWT token pair."""

from contextlib import suppress
from uuid import UUID

from django.contrib.auth import authenticate
from django.db import transaction
from django.utils import timezone
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken, Token, UntypedToken

from accounts.models import AuthSession, User

SESSION_CLAIM = "sid"


def issue_session(user: User) -> RefreshToken:
    session = AuthSession.objects.create(user=user)
    refresh = RefreshToken.for_user(user)
    refresh[SESSION_CLAIM] = str(session.pk)
    return refresh


@transaction.atomic
def sign_in(request, *, email: str, password: str) -> tuple[User, RefreshToken] | None:
    # Serialize issuance with deactivation and password changes on this account.
    account = User.objects.select_for_update().filter(email=email).first()
    user = authenticate(request, email=email, password=password)
    if account is None or user is None or user.pk != account.pk:
        return None
    user.last_login = timezone.now()
    user.save(update_fields=["last_login"])
    return user, issue_session(user)


def session_id(token: Token) -> UUID | None:
    with suppress(ValueError, TypeError, AttributeError):
        return UUID(token.payload.get(SESSION_CLAIM, ""))
    return None


def session_is_live(user: User, token: Token) -> bool:
    return AuthSession.objects.filter(
        pk=session_id(token), user=user, revoked_at__isnull=True
    ).exists()


def revoke_user_sessions(user: User) -> None:
    AuthSession.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=timezone.now())


@transaction.atomic
def sign_out(raw_refresh: str) -> None:
    # A signed, unexpired rotated refresh can close its session but cannot issue tokens.
    with suppress(TokenError):
        token = UntypedToken(raw_refresh)
        if token.payload.get(api_settings.TOKEN_TYPE_CLAIM) != RefreshToken.token_type:
            return
        sessions = AuthSession.objects.filter(pk=session_id(token), revoked_at__isnull=True)
        user_id = sessions.values_list("user_id", flat=True).first()
        if user_id is not None and str(user_id) == str(
            token.payload.get(api_settings.USER_ID_CLAIM)
        ):
            User.objects.select_for_update().get(pk=user_id)
            sessions.update(revoked_at=timezone.now())

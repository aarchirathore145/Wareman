from drf_spectacular.contrib.rest_framework_simplejwt import SimpleJWTScheme
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import AuthenticationFailed
from rest_framework_simplejwt.tokens import Token

from accounts.models import User
from accounts.sessions import session_is_live


class SessionJWTAuthentication(JWTAuthentication):
    def get_user(self, validated_token: Token) -> User:
        user = super().get_user(validated_token)
        if not session_is_live(user, validated_token):
            raise AuthenticationFailed("This session has ended. Sign in again.", "session_revoked")
        return user


class SessionJWTScheme(SimpleJWTScheme):
    target_class = SessionJWTAuthentication

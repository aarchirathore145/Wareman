from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from uuid import uuid4

from django.contrib.auth.models import AbstractUser
from django.contrib.auth.models import UserManager as DjangoUserManager
from django.db import models

from accounts.email import CanonicalEmail, normalize_email
from accounts.roles import ROLE_CAPABILITIES, Capability, Role


class UserManager(DjangoUserManager):
    """Django's user manager; superusers created with ``createsuperuser`` get the admin role."""

    def create_superuser(
        self, username: str, email: str | None = None, password: str | None = None, **extra: Any
    ) -> User:
        extra.setdefault("role", Role.ADMIN)
        return super().create_superuser(username, email, password, **extra)

    @classmethod
    def normalize_email(cls, email: str | None) -> str:
        return normalize_email(email or "")

    def get_by_natural_key(self, username: str) -> User:
        return super().get_by_natural_key(normalize_email(username))


class User(AbstractUser):
    """Application user. Authorization is driven by ``role`` (see accounts.roles)."""

    # Least privilege by default: a user created without an explicit role is read-only.
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.AUDITOR)
    email = models.EmailField(unique=True)
    admin_session_revision = models.PositiveBigIntegerField(default=0, editable=False)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["username"]

    objects = UserManager()

    class Meta:
        ordering = ["username"]
        constraints = [
            # Choices are only enforced by forms/serializers; this enforces them in the DB.
            models.CheckConstraint(
                condition=models.Q(role__in=Role.values), name="user_role_valid"
            ),
            models.CheckConstraint(
                condition=models.Q(email=CanonicalEmail("email")) & ~models.Q(email=""),
                name="user_email_canonical",
            ),
        ]

    @property
    def capabilities(self) -> frozenset[Capability]:
        if not self.is_active:
            return frozenset()
        return ROLE_CAPABILITIES.get(self.role, frozenset())

    def has_capability(self, capability: Capability) -> bool:
        return capability in self.capabilities

    def _version_session_hash(self, session_hash: str) -> str:
        # Django Admin uses its own cookies, independently of the API's AuthSession.
        return f"{self.admin_session_revision}:{session_hash}"

    def get_session_auth_hash(self) -> str:
        return self._version_session_hash(super().get_session_auth_hash())

    def get_session_auth_fallback_hash(self) -> Iterator[str]:
        for session_hash in super().get_session_auth_fallback_hash():
            yield self._version_session_hash(session_hash)

    @property
    def is_admin_role(self) -> bool:
        return self.role == Role.ADMIN


class AuthSession(models.Model):
    """Server-side identity shared by a login's access and refresh tokens."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="auth_sessions")
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"Session for user {self.user_id}"

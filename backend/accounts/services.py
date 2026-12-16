"""Authorized, audited account writes."""

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from accounts.email import normalize_email
from accounts.exceptions import (
    AccountManagementDenied,
    DuplicateEmail,
    DuplicateUsername,
    LastAdministrator,
)
from accounts.models import User
from accounts.roles import Capability, Role
from accounts.sessions import revoke_user_sessions
from accounts.validators import validate_username
from warehouse.models import AuditLog


def lock_active_administrators() -> dict[int, User]:
    """Membership changes share the active Administrator locks, ordered by primary key."""
    users = User.objects.select_for_update().filter(role=Role.ADMIN, is_active=True).order_by("pk")
    return {user.pk: user for user in users}


def _administrators_for(actor: User) -> dict[int, User]:
    administrators = lock_active_administrators()
    current_actor = administrators.get(actor.pk)
    if current_actor is None or not current_actor.has_capability(Capability.MANAGE_USERS):
        raise AccountManagementDenied()
    return administrators


def _record(actor: User, user: User, action: str, *, before=None, after=None) -> None:
    AuditLog.objects.create(
        actor=actor,
        action=action,
        subject_type="account",
        subject_id=user.pk,
        before=before,
        after=after,
    )


def _validate_password(password: str, user: User) -> None:
    try:
        validate_password(password, user)
    except ValidationError as error:
        raise ValidationError({"password": error}) from error


@transaction.atomic
def create_user(
    actor: User,
    *,
    email: str,
    username: str,
    password: str,
    role: Role,
    first_name: str = "",
    last_name: str = "",
) -> User:
    _administrators_for(actor)
    email = normalize_email(email)
    if User.objects.filter(email=email).exists():
        raise DuplicateEmail()
    if User.objects.filter(username__iexact=username).exists():
        raise DuplicateUsername()
    user = User(
        email=email,
        username=username,
        role=role,
        first_name=first_name,
        last_name=last_name,
    )
    user.clean_fields(exclude={"password"})
    try:
        validate_username(username)
    except ValidationError as error:
        raise ValidationError({"username": error}) from error
    _validate_password(password, user)
    user.set_password(password)
    try:
        with transaction.atomic():
            user.save()
    except IntegrityError as error:
        if User.objects.filter(email=email).exists():
            raise DuplicateEmail() from error
        if User.objects.filter(username__iexact=username).exists():
            raise DuplicateUsername() from error
        raise
    _record(
        actor,
        user,
        "account_created",
        after={
            "role": user.role,
            "is_active": True,
        },
    )
    return user


@transaction.atomic
def update_user(
    actor: User,
    user: User,
    *,
    role: Role | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
    is_active: bool | None = None,
) -> User:
    administrators = _administrators_for(actor)
    user = User.objects.select_for_update().get(pk=user.pk)
    if (
        user.pk in administrators
        and len(administrators) == 1
        and (is_active is False or role not in (None, Role.ADMIN))
    ):
        raise LastAdministrator()

    edits = {"role": role, "is_active": is_active, "first_name": first_name, "last_name": last_name}
    after = {
        name: value
        for name, value in edits.items()
        if value is not None and value != getattr(user, name)
    }
    if not after:
        return user
    before = {name: getattr(user, name) for name in after}
    for name, value in after.items():
        setattr(user, name, value)
    fields = list(after)
    deactivated = after.get("is_active") is False
    if deactivated:
        user.admin_session_revision += 1
        fields.append("admin_session_revision")
    user.save(update_fields=fields)
    if deactivated:
        revoke_user_sessions(user)

    if "role" in after:
        _record(
            actor,
            user,
            "account_role_changed",
            before={"role": before["role"]},
            after={"role": user.role},
        )
    if "is_active" in after:
        _record(
            actor,
            user,
            "account_activated" if user.is_active else "account_deactivated",
            before={"is_active": before["is_active"]},
            after={"is_active": user.is_active},
        )
    profile_fields = ("first_name", "last_name")
    profile_after = {name: after[name] for name in profile_fields if name in after}
    if profile_after:
        _record(
            actor,
            user,
            "account_profile_changed",
            before={name: before[name] for name in profile_after},
            after=profile_after,
        )
    return user


@transaction.atomic
def set_user_password(actor: User, user: User, password: str) -> None:
    _administrators_for(actor)
    user = User.objects.select_for_update().get(pk=user.pk)
    _validate_password(password, user)
    user.set_password(password)
    user.save(update_fields=["password"])
    record_password_change(actor, user)


def record_password_change(actor: User, user: User) -> None:
    """Finish a password change inside the transaction holding the account lock."""
    revoke_user_sessions(user)
    _record(actor, user, "account_password_changed")

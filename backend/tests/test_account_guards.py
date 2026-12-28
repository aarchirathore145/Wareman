from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Event
from time import monotonic, sleep

import pytest
from django.contrib import admin as django_admin
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, connections, transaction
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts import services
from accounts.exceptions import AccountManagementDenied, LastAdministrator
from accounts.models import AuthSession, User
from accounts.roles import Role
from accounts.sessions import issue_session
from tests.conftest import PASSWORD
from warehouse.models import AuditLog


def test_normalized_email_collision_at_api_and_database(admin, technician, client_for):
    response = client_for(admin).post(
        "/api/v1/users/",
        {
            "email": f" {technician.email.upper()} ",
            "username": "another",
            "password": PASSWORD,
            "role": Role.TECHNICIAN,
        },
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "duplicate_email"
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create(username="another", email=technician.email)
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create(username="noncanonical", email=technician.email.upper())


def test_database_rejects_unicode_case_and_edge_whitespace():
    User.objects.create(username="normalized", email="worker@bücher.example")
    for email in ("worker@BÜCHER.example", "\tworker@bücher.example\u00a0"):
        with pytest.raises(IntegrityError), transaction.atomic():
            User.objects.create(username="noncanonical", email=email)


def test_account_events_record_safe_changes(admin, client_for):
    client = client_for(admin)
    created = client.post(
        "/api/v1/users/",
        {
            "email": "New.User@Example.Test",
            "username": "new.user",
            "password": PASSWORD,
            "role": Role.TECHNICIAN,
        },
    )
    assert created.status_code == 201, created.json()
    user = User.objects.get(pk=created.json()["id"])
    assert user.email == "new.user@example.test"
    assert user.password != PASSWORD and user.check_password(PASSWORD)
    path = f"/api/v1/users/{user.pk}/"
    assert client.patch(path, {"role": Role.AUDITOR, "is_active": False}).status_code == 200
    assert client.patch(path, {"is_active": True}).status_code == 200

    events = list(
        AuditLog.objects.filter(subject_type="account", subject_id=user.pk).order_by("id")
    )
    assert [event.action for event in events] == [
        "account_created",
        "account_role_changed",
        "account_deactivated",
        "account_activated",
    ]
    assert all(event.actor_id == admin.pk and event.recorded_at for event in events)
    assert events[0].after == {
        "role": "technician",
        "is_active": True,
    }
    assert (events[1].before, events[1].after) == ({"role": "technician"}, {"role": "auditor"})
    assert (events[2].before, events[2].after) == ({"is_active": True}, {"is_active": False})


def test_audit_failure_rolls_back_account_changes(admin, technician, monkeypatch):
    def fail(**kwargs):
        raise IntegrityError("test audit write failure")

    monkeypatch.setattr(AuditLog.objects, "create", fail)
    with pytest.raises(IntegrityError, match="audit write failure"):
        services.update_user(admin, technician, role=Role.AUDITOR, is_active=False)
    technician.refresh_from_db()
    assert technician.is_active and technician.role == Role.TECHNICIAN


def test_account_api_redacts_unexpected_database_errors(admin, client_for, monkeypatch, caplog):
    marker = "synthetic diagnostic that represents private row data"

    def fail(**kwargs):
        raise IntegrityError(marker)

    monkeypatch.setattr(AuditLog.objects, "create", fail)
    response = client_for(admin).post(
        "/api/v1/users/",
        {
            "email": "new@example.test",
            "username": "new",
            "password": PASSWORD,
            "role": Role.AUDITOR,
        },
    )
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "server_error"
    assert marker not in response.content.decode() and marker not in caplog.text
    assert "Unhandled UserViewSet error (IntegrityError)" in caplog.text
    assert not User.objects.filter(username="new").exists()


def test_account_service_checks_the_current_actor(technician, auditor):
    with pytest.raises(AccountManagementDenied):
        services.update_user(technician, auditor, role=Role.ADMIN)


def test_direct_account_commands_validate_passwords_and_email(admin, technician):
    fields = {
        "email": "new-user@example.test",
        "username": "new-user",
        "password": PASSWORD,
        "role": Role.TECHNICIAN,
    }
    with pytest.raises(ValidationError) as invalid_email:
        services.create_user(admin, **(fields | {"email": "invalid"}))
    assert "email" in invalid_email.value.message_dict
    with pytest.raises(ValidationError) as invalid_password:
        services.create_user(admin, **(fields | {"password": "short"}))
    assert "password" in invalid_password.value.message_dict
    with pytest.raises(ValidationError) as invalid_reset:
        services.set_user_password(admin, technician, "short")
    assert "password" in invalid_reset.value.message_dict
    technician.refresh_from_db()
    assert technician.check_password(PASSWORD)
    assert not User.objects.filter(username="new-user").exists()
    assert not AuditLog.objects.exists()


def test_pre_migration_tokens_cannot_access_or_refresh(technician, client_for):
    refresh = RefreshToken.for_user(technician)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {refresh.access_token}")
    assert client.get("/api/v1/auth/me/").status_code == 401
    assert APIClient().post("/api/v1/auth/refresh/", {"refresh": str(refresh)}).status_code == 401
    assert client_for(technician).get("/api/v1/auth/me/").status_code == 200


def test_django_admin_accounts_are_read_only(admin_client, technician):
    assert not django_admin.site.is_registered(AuditLog)
    change = reverse("admin:accounts_user_change", args=[technician.pk])
    assert admin_client.get(change).status_code == 200
    assert admin_client.post(change, {"role": Role.ADMIN, "is_active": False}).status_code == 403
    assert admin_client.post(reverse("admin:accounts_user_add"), {}).status_code == 403
    assert (
        admin_client.post(
            reverse("admin:accounts_user_delete", args=[technician.pk]), {"post": "yes"}
        ).status_code
        == 403
    )
    technician.refresh_from_db()
    assert technician.is_active and technician.role == Role.TECHNICIAN


def test_demoted_staff_cannot_keep_using_django_admin(admin_user, admin_client, admin):
    services.update_user(admin, admin_user, role=Role.AUDITOR)
    assert admin_client.get(reverse("admin:index")).status_code == 302


def test_admin_cookie_stays_revoked_after_reactivation(admin, admin_user, admin_client):
    services.update_user(admin, admin_user, is_active=False)
    services.update_user(admin, admin_user, is_active=True)
    assert admin_client.get(reverse("admin:index")).status_code == 302
    admin_user.refresh_from_db()
    admin_client.force_login(admin_user)
    assert admin_client.get(reverse("admin:index")).status_code == 200


def test_django_admin_password_change_is_audited_and_revokes_api_sessions(admin_user, admin_client):
    token = issue_session(admin_user)
    response = admin_client.post(
        reverse("admin:password_change"),
        {
            "old_password": PASSWORD,
            "new_password1": "Long-New-Passphrase-71",
            "new_password2": "Long-New-Passphrase-71",
        },
    )
    assert response.url == reverse("admin:password_change_done")
    assert admin_client.get(reverse("admin:index")).status_code == 200
    assert AuthSession.objects.filter(user=admin_user, revoked_at__isnull=False).count() == 1
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token.access_token}")
    assert client.get("/api/v1/auth/me/").status_code == 401
    audit = AuditLog.objects.get()
    assert (audit.actor_id, audit.subject_id, audit.action, audit.before, audit.after) == (
        admin_user.pk,
        admin_user.pk,
        "account_password_changed",
        None,
        None,
    )


def test_admin_password_change_rolls_back_if_audit_write_fails(
    admin_user, admin_client, monkeypatch, caplog
):
    issue_session(admin_user)
    old_hash = admin_user.password

    def fail(**kwargs):
        raise IntegrityError("test audit write failure")

    monkeypatch.setattr(AuditLog.objects, "create", fail)
    response = admin_client.post(
        reverse("admin:password_change"),
        {
            "old_password": PASSWORD,
            "new_password1": "Long-New-Passphrase-71",
            "new_password2": "Long-New-Passphrase-71",
        },
    )
    assert response.status_code == 500
    assert "test audit write failure" not in response.content.decode() + caplog.text
    assert "Unhandled Django Admin account error (IntegrityError)" in caplog.text
    admin_user.refresh_from_db()
    assert admin_user.password == old_hash
    assert AuthSession.objects.filter(user=admin_user, revoked_at__isnull=True).count() == 1


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_concurrent_admin_changes_keep_one_active_administrator(make_user):
    if connection.vendor != "postgresql":
        pytest.skip("independent row locking is tested on PostgreSQL")
    first = make_user(Role.ADMIN)
    second = make_user(Role.ADMIN)
    deactivated = Event()
    allow_commit = Event()
    second_pid = Queue()

    def deactivate_first():
        try:
            with transaction.atomic():
                services.update_user(first, first, is_active=False)
                deactivated.set()
                assert allow_commit.wait(timeout=10), "Timed out waiting to commit deactivation"
        finally:
            connections.close_all()

    def demote_second():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                second_pid.put(cursor.fetchone()[0])
            with pytest.raises(LastAdministrator):
                services.update_user(second, second, role=Role.AUDITOR)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as workers:
        first_request = workers.submit(deactivate_first)
        try:
            assert deactivated.wait(timeout=5)
            second_request = workers.submit(demote_second)
            pid = second_pid.get(timeout=5)
            deadline = monotonic() + 4
            with connection.cursor() as cursor:
                while monotonic() < deadline:
                    cursor.execute("SELECT pg_blocking_pids(%s)", [pid])
                    if cursor.fetchone()[0]:
                        break
                    sleep(0.01)
                else:
                    pytest.fail("The second Administrator was never blocked on the first write")
        finally:
            allow_commit.set()
        first_request.result(timeout=5)
        second_request.result(timeout=5)
    assert User.objects.filter(role=Role.ADMIN, is_active=True).count() == 1
    assert AuditLog.objects.filter(subject_type="account").count() == 1

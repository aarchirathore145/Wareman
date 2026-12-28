from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep

import pytest
from django.db import connection, connections, transaction
from rest_framework.test import APIClient

from accounts.models import AuthSession
from tests.conftest import PASSWORD

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

LOGIN = "/api/v1/auth/login/"
REFRESH = "/api/v1/auth/refresh/"
LOGOUT = "/api/v1/auth/logout/"
ME = "/api/v1/auth/me/"


@pytest.fixture(autouse=True)
def _postgresql():
    if connection.vendor != "postgresql":
        pytest.skip("This test requires PostgreSQL row locking on separate connections")


def _while_first_write_is_uncommitted(first_write, second_write):
    """Observe the second transaction waiting before letting the first one commit."""
    backend_pid = Queue()

    def run_second():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                backend_pid.put(cursor.fetchone()[0])
            return second_write()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            first_response = first_write()
            future = pool.submit(run_second)
            pid = backend_pid.get(timeout=5)
            with connection.cursor() as cursor:
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    cursor.execute("SELECT pg_blocking_pids(%s)", [pid])
                    if cursor.fetchone()[0]:
                        break
                    if future.done():
                        pytest.fail("The second request completed without waiting for the lock")
                    sleep(0.01)
                else:
                    pytest.fail("The second request never acquired a lock wait")
        return first_response, future.result(timeout=5)


def _login(user):
    return APIClient().post(LOGIN, {"email": user.email, "password": PASSWORD})


def _refresh(refresh):
    return APIClient().post(REFRESH, {"refresh": refresh})


def _logout(refresh):
    return APIClient().post(LOGOUT, {"refresh": refresh})


def _assert_revoked(pair):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {pair['access']}")
    assert client.get(ME).status_code == 401
    assert _refresh(pair["refresh"]).status_code == 401


@pytest.mark.parametrize("operation", ["login", "refresh"])
def test_deactivation_wins_against_session_requests(admin, technician, client_for, operation):
    operator = client_for(admin)
    existing = _login(technician).json()
    user_path = f"/api/v1/users/{technician.pk}/"

    def submit():
        return _login(technician) if operation == "login" else _refresh(existing["refresh"])

    deactivation, session_request = _while_first_write_is_uncommitted(
        lambda: operator.patch(user_path, {"is_active": False}),
        submit,
    )
    assert deactivation.status_code == 200
    assert session_request.status_code == 401
    assert operator.patch(user_path, {"is_active": True}).status_code == 200
    assert AuthSession.objects.filter(user=technician).count() == 1
    _assert_revoked(existing)


def test_deactivation_closes_session_that_wins_login_race(admin, technician, client_for):
    operator = client_for(admin)
    login, deactivation = _while_first_write_is_uncommitted(
        lambda: _login(technician),
        lambda: operator.patch(f"/api/v1/users/{technician.pk}/", {"is_active": False}),
    )
    assert login.status_code == deactivation.status_code == 200
    _assert_revoked(login.json())


@pytest.mark.parametrize("first_action", ["logout", "refresh"])
def test_logout_and_refresh_cannot_leave_a_live_session(technician, first_action):
    existing = _login(technician).json()
    token = existing["refresh"]

    if first_action == "logout":
        logout, refresh = _while_first_write_is_uncommitted(
            lambda: _logout(token), lambda: _refresh(token)
        )
        assert refresh.status_code == 401
    else:
        refresh, logout = _while_first_write_is_uncommitted(
            lambda: _refresh(token), lambda: _logout(token)
        )
        assert refresh.status_code == 200
        _assert_revoked(refresh.json())
    assert logout.status_code == 204
    _assert_revoked(existing)


def test_concurrent_refresh_requests_rotate_once(technician):
    token = _login(technician).json()["refresh"]
    first, second = _while_first_write_is_uncommitted(
        lambda: _refresh(token), lambda: _refresh(token)
    )
    assert first.status_code == 200
    assert second.status_code == 401
    assert _refresh(first.json()["refresh"]).status_code == 200

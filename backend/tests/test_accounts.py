from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework.throttling import ScopedRateThrottle

from accounts.models import User
from accounts.roles import Role
from accounts.sessions import issue_session
from tests.conftest import PASSWORD

LOGIN, REFRESH, LOGOUT, ME, USERS = (
    "/api/v1/auth/login/",
    "/api/v1/auth/refresh/",
    "/api/v1/auth/logout/",
    "/api/v1/auth/me/",
    "/api/v1/users/",
)
NEW_PASSWORD = "Another-Strong-Pass-42"


def login(name: str, password: str = PASSWORD):
    return APIClient().post(
        LOGIN, {"email": f"{name}@example.test", "password": password}, format="json"
    )


def bearer(access: str) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    return client


class TestAuthentication:
    def test_login_returns_tokens_and_profile(self, technician):
        response = login("technician")
        assert "no-store" in response["Cache-Control"]
        body = response.json()
        assert {"access", "refresh", "user"} <= body.keys()
        assert body["user"]["capabilities"] == ["operate_stock"]

    def test_expired_and_malformed_credentials_are_refused(self, technician):
        refresh = issue_session(technician)
        access = refresh.access_token
        expired = timezone.now() - timedelta(days=2)
        access.set_exp(from_time=expired)
        refresh.set_exp(from_time=expired)
        for value in (str(access), "malformed-credential"):
            response = bearer(value).get(ME)
            assert response.status_code == 401
            assert "no-store" in response["Cache-Control"]
        for value in (str(refresh), "malformed-credential"):
            response = APIClient().post(REFRESH, {"refresh": value})
            assert response.status_code == 401
            assert "no-store" in response["Cache-Control"]

    @pytest.mark.parametrize("role", (Role.ADMIN, Role.AUDITOR, Role.TECHNICIAN))
    def test_normalized_email_login_for_each_role(self, role, make_user):
        user = make_user(role)
        response = APIClient().post(
            LOGIN, {"email": f" {user.email.upper()} ", "password": PASSWORD}
        )
        assert response.status_code == 200
        assert response.json()["user"]["role"] == role
        assert response.json()["user"]["email"] == user.email
        assert bearer(response.json()["access"]).get(ME).json()["id"] == user.pk

    @pytest.mark.parametrize(
        ("username", "password"), [("technician", "wrong-password-1"), ("ghost", PASSWORD)]
    )
    def test_bad_credentials_share_one_generic_error(self, technician, username, password):
        response = login(username, password)
        assert response.status_code == 401
        # Same message for unknown user and wrong password: no account enumeration.
        assert response.json()["error"]["message"].startswith("No active account")

    def test_refresh_rotates_and_old_refresh_token_is_rejected(self, technician):
        refresh = login("technician").json()["refresh"]
        rotated = APIClient().post(REFRESH, {"refresh": refresh}, format="json")
        assert rotated.status_code == 200 and rotated.json()["refresh"] != refresh

        reused = APIClient().post(REFRESH, {"refresh": refresh}, format="json")
        assert reused.status_code == 401

    def test_logout_revokes_refresh_token(self, technician):
        refresh = login("technician").json()["refresh"]
        assert APIClient().post(LOGOUT, {"refresh": refresh}, format="json").status_code == 204
        assert APIClient().post(REFRESH, {"refresh": refresh}, format="json").status_code == 401

    def test_logout_revokes_original_and_rotated_credentials_only_for_its_session(self, technician):
        original = login("technician").json()
        independent = login("technician").json()
        rotated = APIClient().post(REFRESH, {"refresh": original["refresh"]}).json()
        assert APIClient().post(LOGOUT, {"refresh": original["refresh"]}).status_code == 204
        for pair in (original, rotated):
            assert bearer(pair["access"]).get(ME).status_code == 401
            assert APIClient().post(REFRESH, {"refresh": pair["refresh"]}).status_code == 401
        assert bearer(independent["access"]).get(ME).status_code == 200
        assert APIClient().post(REFRESH, {"refresh": independent["refresh"]}).status_code == 200

    def test_logout_is_idempotent(self):
        assert APIClient().post(LOGOUT, {"refresh": "garbage"}, format="json").status_code == 204

    def test_login_is_rate_limited(self, technician, monkeypatch):
        # Pin the rate so the test is independent of LOGIN_THROTTLE_RATE in the environment.
        monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", {"login": "5/min"})
        statuses = [login("technician", "wrong-password-1").status_code for _ in range(6)]
        assert statuses[:5] == [401] * 5
        assert statuses[5] == 429
        assert login("technician").json()["error"]["code"] == "throttled"


class TestUserAdministration:
    @pytest.mark.parametrize("role", [Role.TECHNICIAN, Role.AUDITOR])
    def test_admin_creates_user_who_can_log_in(self, admin, client_for, role):
        response = client_for(admin).post(
            USERS,
            {
                "username": "new.user",
                "email": "new.user@example.test",
                "password": NEW_PASSWORD,
                "role": role,
                "first_name": "Ana",
            },
        )
        assert response.status_code == 201, response.content
        assert response.json()["role"] == role
        assert login("new.user", NEW_PASSWORD).status_code == 200

    def test_admin_can_create_another_admin(self, admin, client_for):
        response = client_for(admin).post(
            USERS,
            {
                "username": "new-admin",
                "email": "new-admin@example.test",
                "password": NEW_PASSWORD,
                "role": "admin",
            },
        )
        assert response.status_code == 201
        tokens = login("new-admin", NEW_PASSWORD).json()
        assert bearer(tokens["access"]).get(USERS).status_code == 200

    def test_usernames_are_unique_case_insensitively(self, admin, technician, client_for):
        response = client_for(admin).post(
            USERS,
            {
                "username": "TECHNICIAN",
                "email": "other@example.test",
                "password": NEW_PASSWORD,
                "role": "auditor",
            },
        )
        assert response.status_code == 400
        assert "username" in response.json()["error"]["fields"]

    @pytest.mark.parametrize("password", ["short1!", "has a space in it 123", "123456789012345"])
    def test_password_policy(self, admin, client_for, password):
        response = client_for(admin).post(
            USERS,
            {
                "username": "weak",
                "email": "weak@example.test",
                "password": password,
                "role": "auditor",
            },
        )
        assert response.status_code == 400
        assert "password" in response.json()["error"]["fields"]

    def test_change_role(self, admin, technician, client_for):
        response = client_for(admin).patch(f"{USERS}{technician.pk}/", {"role": "auditor"})
        assert response.status_code == 200
        technician.refresh_from_db()
        assert technician.role == Role.AUDITOR

    def test_role_change_applies_to_existing_tokens(self, admin, technician, client_for):
        tech_client = client_for(technician)
        client_for(admin).patch(f"{USERS}{technician.pk}/", {"role": "auditor"})
        # Role is read from the DB on every request, not baked into the token.
        assert tech_client.get(ME).json()["capabilities"] == [
            "view_dashboard",
            "view_warehouse_history",
        ]
        assert tech_client.post("/api/v1/pallets/", {}).status_code == 403

    def test_only_the_final_active_admin_is_protected(self, admin, make_user, client_for):
        other_admin = make_user(Role.ADMIN)
        client = client_for(admin)
        assert client.patch(f"{USERS}{other_admin.pk}/", {"is_active": False}).status_code == 200
        for response in (
            client.patch(f"{USERS}{admin.pk}/", {"is_active": False}),
            client.patch(f"{USERS}{admin.pk}/", {"role": "auditor"}),
        ):
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "last_administrator"

    def test_deactivation_revokes_access_immediately(self, admin, technician, client_for):
        tokens = login("technician").json()
        response = client_for(admin).patch(f"{USERS}{technician.pk}/", {"is_active": False})
        assert response.status_code == 200 and response.json()["is_active"] is False

        assert bearer(tokens["access"]).get(ME).status_code == 401
        assert (
            APIClient().post(REFRESH, {"refresh": tokens["refresh"]}, format="json").status_code
            == 401
        )
        assert login("technician").status_code == 401

    def test_reactivation_restores_access(self, admin, technician, client_for):
        old = login("technician").json()
        client = client_for(admin)
        client.patch(f"{USERS}{technician.pk}/", {"is_active": False})
        client.patch(f"{USERS}{technician.pk}/", {"is_active": True})
        assert bearer(old["access"]).get(ME).status_code == 401
        assert APIClient().post(REFRESH, {"refresh": old["refresh"]}).status_code == 401
        assert login("technician").status_code == 200

    def test_password_reset_signs_user_out_everywhere(self, admin, technician, client_for):
        tokens = login("technician").json()
        response = client_for(admin).post(
            f"{USERS}{technician.pk}/set-password/", {"password": NEW_PASSWORD}
        )
        assert response.status_code == 204

        assert bearer(tokens["access"]).get(ME).status_code == 401
        assert (
            APIClient().post(REFRESH, {"refresh": tokens["refresh"]}, format="json").status_code
            == 401
        )
        assert login("technician").status_code == 401
        assert login("technician", NEW_PASSWORD).status_code == 200

    def test_no_delete_endpoint(self, admin, technician, client_for):
        response = client_for(admin).delete(f"{USERS}{technician.pk}/")
        assert response.status_code == 405
        assert User.objects.filter(pk=technician.pk).exists()

    def test_list_filters(self, admin, technician, auditor, client_for):
        body = client_for(admin).get(f"{USERS}?role=technician").json()
        assert [user["username"] for user in body["results"]] == ["technician"]

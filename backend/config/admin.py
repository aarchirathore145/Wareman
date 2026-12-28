from django.contrib.admin import AdminSite
from django.contrib.admin.apps import AdminConfig
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from django.views.defaults import server_error

from accounts.email import normalize_email
from accounts.roles import Capability


class WaremanAdminSite(AdminSite):
    def has_permission(self, request) -> bool:
        return super().has_permission(request) and request.user.has_capability(
            Capability.MANAGE_USERS
        )

    def _database_error_response(self, request, error):
        from core.exceptions import log_sensitive_error

        log_sensitive_error("Django Admin account", error)
        return server_error(request)

    @method_decorator(csrf_protect)
    def login(self, request, extra_context=None):
        if request.method != "POST":
            return super().login(request, extra_context)

        from accounts.models import User

        try:
            with transaction.atomic():
                # Django may upgrade a password hash during authentication.
                email = normalize_email(request.POST.get("username", ""))
                User.objects.select_for_update().filter(email=email).first()
                return super().login(request, extra_context)
        except DatabaseError as error:
            return self._database_error_response(request, error)

    def password_change(self, request, extra_context=None):
        if request.method != "POST":
            return super().password_change(request, extra_context)

        from accounts.models import User
        from accounts.services import record_password_change

        try:
            with transaction.atomic():
                request.user = User.objects.select_for_update().get(pk=request.user.pk)
                if not self.has_permission(request):
                    raise PermissionDenied
                response = super().password_change(request, extra_context)
                if response.status_code == 302:
                    record_password_change(request.user, request.user)
                return response
        except DatabaseError as error:
            return self._database_error_response(request, error)


class WaremanAdminConfig(AdminConfig):
    default_site = "config.admin.WaremanAdminSite"

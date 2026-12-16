from rest_framework import status

from core.exceptions import DomainError


class AccountManagementDenied(DomainError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "permission_denied"
    default_message = "Only active Administrators can manage accounts."


class LastAdministrator(DomainError):
    code = "last_administrator"
    default_message = "Keep at least one active Administrator."


class DuplicateEmail(DomainError):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "duplicate_email"
    default_message = "An account with this email already exists."
    field = "email"


class DuplicateUsername(DomainError):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "duplicate_username"
    default_message = "A user with this username already exists."
    field = "username"

from django.apps import AppConfig
from django.db.backends.signals import connection_created

from accounts.email import register_sqlite_email_function


class AccountsConfig(AppConfig):
    name = "accounts"
    verbose_name = "Accounts"

    def ready(self):
        connection_created.connect(register_sqlite_email_function)

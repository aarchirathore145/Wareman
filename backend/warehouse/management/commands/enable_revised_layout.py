from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from warehouse.mode import LegacyInventoryPresent, enable_revised_layout


class Command(BaseCommand):
    help = "Enable the revised layout on an explicitly named disposable database."

    def add_arguments(self, parser):
        parser.add_argument("--confirm-database", required=True)

    def handle(self, *args, **options):
        if options["confirm_database"] != str(connection.settings_dict["NAME"]):
            raise CommandError("--confirm-database must match the configured database name.")
        try:
            enable_revised_layout()
        except LegacyInventoryPresent as error:
            raise CommandError(error.message) from error
        self.stdout.write("Revised layout enabled for this database.")

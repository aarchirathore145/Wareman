from django.core.management.base import BaseCommand, CommandError

from warehouse.ledger import reconcile_ledger
from warehouse.mode import WarehouseModeUnavailable


class Command(BaseCommand):
    help = "Verify that revised on-hand units match the ledger for every pallet and lot."

    def handle(self, *args, **options):
        try:
            differences = reconcile_ledger()
        except WarehouseModeUnavailable as error:
            raise CommandError(error.message) from error
        if differences:
            for difference in differences:
                self.stderr.write(
                    f"{difference.pallet_code} / {difference.sku} / {difference.lot_code}: "
                    f"on hand {difference.on_hand_units}, ledger {difference.ledger_units}"
                )
            raise CommandError(f"{len(differences)} pallet-lot balance differences.")
        self.stdout.write(self.style.SUCCESS("Every revised pallet-lot balance reconciles."))

"""Compare confirmed inventory with the signed quantity ledger."""

from collections import defaultdict
from dataclasses import dataclass

from warehouse.mode import WarehouseMode, require_mode
from warehouse.models import ON_HAND_PALLET_STATES, PalletLine, StockLedgerEntry
from warehouse.reporting_selectors import report_snapshot


@dataclass(frozen=True)
class LedgerDifference:
    pallet_code: str
    sku: str
    lot_code: str
    on_hand_units: int
    ledger_units: int


def reconcile_ledger() -> list[LedgerDifference]:
    with report_snapshot():
        require_mode(WarehouseMode.REVISED)
        on_hand = {
            (code, sku, lot): units
            for code, sku, lot, units in PalletLine.objects.filter(
                pallet__state__in=ON_HAND_PALLET_STATES,
            )
            .values_list("pallet__code", "lot__product__sku", "lot__lot_code", "units")
            .iterator()
        }
        posted: dict[tuple[str, str, str], int] = defaultdict(int)
        for code, sku, lot, units in StockLedgerEntry.objects.values_list(
            "pallet__code",
            "lot__product__sku",
            "lot__lot_code",
            "units_delta",
        ).iterator():
            posted[code, sku, lot] += units
    return [
        LedgerDifference(*key, on_hand.get(key, 0), posted.get(key, 0))
        for key in sorted(on_hand.keys() | posted.keys())
        if on_hand.get(key, 0) != posted.get(key, 0)
    ]

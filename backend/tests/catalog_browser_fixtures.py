"""Synthetic catalog cases for the isolated revised browser suite."""

import os

from django.db import connection, transaction

from warehouse.mode import WarehouseMode, warehouse_mode
from warehouse.models import (
    Lot,
    PalletLine,
    Product,
    Receipt,
    RevisedPallet,
    RevisedPalletState,
    Shipment,
)


@transaction.atomic
def seed() -> None:
    confirmed = os.environ.get("REVISED_BROWSER_FIXTURE_DATABASE")
    if not confirmed or confirmed != str(connection.settings_dict["NAME"]):
        raise RuntimeError("Confirm the disposable test database before seeding catalog fixtures.")
    if (
        warehouse_mode() != WarehouseMode.REVISED
        or Product.objects.exists()
        or Shipment.objects.exists()
    ):
        raise RuntimeError("Catalog fixtures require an empty revised catalog.")
    receipt = Receipt.objects.create(reference="M4-TEST-RECEIPT")
    shipment = Shipment.objects.create(reference="M4-TEST-SHIPMENT")
    product = Product.objects.create(
        sku="M4-FIXTURE-SKU", display_name="Demo component", category_code="DEMO_GENERAL"
    )
    lot = Lot.objects.create(product=product, lot_code="M4-FIXTURE-LOT")
    for code, state, outbound, units in (
        ("M4-STAGED", RevisedPalletState.STAGED_OUT, shipment, 6),
        ("M4-HISTORY", RevisedPalletState.DISPATCHED, shipment, 9007199254740993),
    ):
        pallet = RevisedPallet.objects.create(
            code=code,
            state=state,
            category_code=product.category_code,
            receipt=receipt,
            shipment=outbound,
        )
        PalletLine.objects.create(pallet=pallet, lot=lot, units=units)

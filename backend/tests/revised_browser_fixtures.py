"""Synthetic floor plan fixtures for the isolated revised Playwright suite."""

import os
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone

from warehouse.mode import WarehouseMode, warehouse_mode
from warehouse.models import Location, Occupancy, Receipt, RevisedPallet, RevisedPalletState, Zone


@transaction.atomic
def seed() -> None:
    confirmed = os.environ.get("REVISED_BROWSER_FIXTURE_DATABASE")
    if not confirmed or confirmed != str(connection.settings_dict["NAME"]):
        raise RuntimeError(
            "Confirm the disposable database using REVISED_BROWSER_FIXTURE_DATABASE."
        )
    if warehouse_mode() != WarehouseMode.REVISED:
        raise RuntimeError(
            "Enable the revised layout before seeding the isolated browser fixtures."
        )
    if Receipt.objects.exists() or RevisedPallet.objects.exists() or Occupancy.objects.exists():
        raise RuntimeError("Revised browser fixtures require an empty revised inventory.")

    receipt = Receipt.objects.create(reference="TEST-BROWSER-RECEIPT")
    for code, category in (
        ("M3-ELIGIBLE", "DEMO_GENERAL"),
        ("M3-NO-MATCH", "TEST_UNSUPPORTED"),
    ):
        RevisedPallet.objects.create(
            code=code,
            category_code=category,
            receipt=receipt,
            state=RevisedPalletState.STAGED_IN,
        )
    placed = RevisedPallet.objects.create(
        code="M3-STORED",
        category_code="DEMO_GENERAL",
        receipt=receipt,
        state=RevisedPalletState.STORED,
    )
    now = timezone.now()
    Occupancy.objects.create(
        location=Location.objects.get(code="C1"),
        pallet=placed,
        started_at=now - timedelta(hours=1),
        ended_at=now,
    )
    Occupancy.objects.create(
        location=Location.objects.get(code="B1"), pallet=placed, started_at=now
    )
    Location.objects.filter(code="D1").update(is_blocked=True, maintenance_reason="Demo inspection")
    Zone.objects.filter(code="DEMO_NORTH").update(occupied_slot_cap=2)
    Zone.objects.filter(code="DEMO_SOUTH").update(occupied_slot_cap=0)

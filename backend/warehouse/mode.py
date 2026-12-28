"""Fence legacy stock writers when an isolated database enables the revised layout."""

from django.db import models, transaction
from rest_framework import status

from core.exceptions import DomainError
from warehouse.models import Movement, Pallet, Warehouse


class WarehouseMode(models.TextChoices):
    LEGACY = "legacy", "Legacy"
    REVISED = "revised", "Revised"


class WarehouseModeUnavailable(DomainError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "warehouse_mode_unavailable"
    default_message = "This warehouse operation is unavailable in the current layout mode."


class LegacyInventoryPresent(DomainError):
    code = "legacy_inventory_present"
    default_message = (
        "Enable the revised layout only on an isolated database without legacy stock "
        "or movement history."
    )


def warehouse_mode() -> WarehouseMode:
    return (
        WarehouseMode.REVISED
        if Warehouse.objects.get().revised_layout_enabled
        else WarehouseMode.LEGACY
    )


def require_mode(expected: WarehouseMode) -> None:
    if warehouse_mode() != expected:
        raise WarehouseModeUnavailable()


def lock_legacy_writer() -> None:
    # Serialize switching modes with every legacy stock write, including CLI callers.
    if Warehouse.objects.select_for_update().get().revised_layout_enabled:
        raise WarehouseModeUnavailable()


@transaction.atomic
def enable_revised_layout() -> None:
    warehouse = Warehouse.objects.select_for_update().get()
    if warehouse.revised_layout_enabled:
        return
    if Pallet.objects.exists() or Movement.objects.exists():
        raise LegacyInventoryPresent()
    warehouse.revised_layout_enabled = True
    warehouse.save(update_fields=["revised_layout_enabled"])

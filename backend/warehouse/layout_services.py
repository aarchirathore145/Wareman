"""Authorized, audited maintenance and zone configuration commands."""

import re

from django.db import transaction
from rest_framework import status

from accounts.models import User
from accounts.roles import Capability
from core.exceptions import DomainError
from warehouse.mode import WarehouseMode, require_mode
from warehouse.models import AuditLog, Location, LocationKind, Occupancy, Zone

CATEGORY_CODE = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,31}")


class LayoutWriteDenied(DomainError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "layout_write_denied"
    default_message = "Only an active Administrator can change the warehouse layout."


class LayoutTargetNotFound(DomainError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "layout_target_not_found"
    default_message = "The location or zone was not found."


class InvalidMaintenanceReason(DomainError):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "invalid_maintenance_reason"
    default_message = "Enter a maintenance reason."
    field = "reason"


class InvalidZoneCap(DomainError):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "invalid_zone_cap"
    default_message = "The occupied-slot cap must be between zero and the zone's rack count."
    field = "occupied_slot_cap"


class InvalidCategories(DomainError):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "invalid_categories"
    default_message = (
        "Use distinct category codes of up to 32 letters, digits, underscores or hyphens."
    )
    field = "allowed_categories"


class LayoutChangeConflict(DomainError):
    code = "layout_change_conflict"


def _authorize(actor: User) -> None:
    current_actor = User.objects.filter(pk=actor.pk).first()
    if not current_actor or not current_actor.has_capability(Capability.MANAGE_WAREHOUSE):
        raise LayoutWriteDenied()


def _record_change(actor: User, subject, action: str, before: dict, after: dict) -> None:
    AuditLog.objects.create(
        actor_id=actor.pk,
        subject_type=subject._meta.model_name,
        subject_id=subject.pk,
        action=action,
        before=before,
        after=after,
    )


def _lock_rack(actor: User, code: str) -> Location:
    require_mode(WarehouseMode.REVISED)
    _authorize(actor)
    location = Location.objects.filter(code=code, warehouse__revised_layout_enabled=True).first()
    if location is None:
        raise LayoutTargetNotFound()
    if not location.is_storage:
        raise LayoutChangeConflict("The dock cannot be blocked or reopened.")
    # The zone exists even when the rack is empty. Future placement shares these locks.
    Zone.objects.select_for_update().get(pk=location.zone_id)
    rack = Location.objects.select_for_update().get(pk=location.pk)
    _authorize(actor)
    return rack


def _maintenance_values(rack: Location) -> dict:
    return {"is_blocked": rack.is_blocked, "maintenance_reason": rack.maintenance_reason}


@transaction.atomic
def block_rack(actor: User, *, code: str, reason: str) -> None:
    rack = _lock_rack(actor, code)
    reason = reason.strip()
    if not reason or "\0" in reason:
        raise InvalidMaintenanceReason()
    if rack.is_blocked:
        raise LayoutChangeConflict("This rack is already blocked.")
    if Occupancy.objects.filter(location=rack, ended_at__isnull=True).exists():
        raise LayoutChangeConflict("Only an empty rack can be blocked.")
    before = _maintenance_values(rack)
    rack.is_blocked = True
    rack.maintenance_reason = reason
    rack.save(update_fields=["is_blocked", "maintenance_reason"])
    _record_change(actor, rack, "rack_blocked", before, _maintenance_values(rack))


@transaction.atomic
def reopen_rack(actor: User, *, code: str) -> None:
    rack = _lock_rack(actor, code)
    if not rack.is_blocked:
        raise LayoutChangeConflict("Only a blocked rack can be reopened.")
    if Occupancy.objects.filter(location=rack, ended_at__isnull=True).exists():
        raise LayoutChangeConflict("Reopening requires an empty rack.")
    before = _maintenance_values(rack)
    rack.is_blocked = False
    rack.maintenance_reason = ""
    rack.save(update_fields=["is_blocked", "maintenance_reason"])
    _record_change(actor, rack, "rack_reopened", before, _maintenance_values(rack))


def _category_codes(values: list[str]) -> list[str]:
    if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
        raise InvalidCategories()
    codes = [value.strip().upper() for value in values]
    if any(not CATEGORY_CODE.fullmatch(code) for code in codes) or len(codes) != len(set(codes)):
        raise InvalidCategories()
    return sorted(codes)


def _zone_policy(zone: Zone) -> dict:
    return {
        "occupied_slot_cap": zone.occupied_slot_cap,
        "allowed_categories": zone.allowed_categories,
    }


@transaction.atomic
def update_zone(
    actor: User,
    *,
    code: str,
    occupied_slot_cap: int | None = None,
    allowed_categories: list[str] | None = None,
) -> None:
    require_mode(WarehouseMode.REVISED)
    _authorize(actor)
    zone = (
        Zone.objects.select_for_update(of=("self",))
        .filter(code=code, warehouse__revised_layout_enabled=True)
        .first()
    )
    if zone is None:
        raise LayoutTargetNotFound()
    racks = list(
        Location.objects.select_for_update()
        .filter(zone=zone, kind=LocationKind.STORAGE)
        .order_by("pk")
    )
    _authorize(actor)
    before = _zone_policy(zone)
    cap = zone.occupied_slot_cap if occupied_slot_cap is None else occupied_slot_cap
    categories = (
        zone.allowed_categories
        if allowed_categories is None
        else _category_codes(allowed_categories)
    )
    if type(cap) is not int or not 0 <= cap <= len(racks):
        raise InvalidZoneCap()
    placed_categories = list(
        Occupancy.objects.filter(location__in=racks, ended_at__isnull=True).values_list(
            "pallet__category_code", flat=True
        )
    )
    if cap < len(placed_categories):
        raise LayoutChangeConflict("The new cap is lower than the number of occupied racks.")
    if not set(placed_categories).issubset(categories):
        raise LayoutChangeConflict("The new category rules would invalidate an existing placement.")
    after = {"occupied_slot_cap": cap, "allowed_categories": categories}
    if after != before:
        zone.occupied_slot_cap = cap
        zone.allowed_categories = categories
        zone.save(update_fields=["occupied_slot_cap", "allowed_categories"])
        _record_change(actor, zone, "zone_configured", before, after)

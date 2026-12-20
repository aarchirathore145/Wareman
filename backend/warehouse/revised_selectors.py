"""Read the revised floor plan, occupancy and optional placement eligibility."""

from collections import Counter
from dataclasses import dataclass

from django.db import models
from django.db.models import Exists, F, FilteredRelation, OuterRef, Q, Subquery
from rest_framework import status

from accounts.models import User
from accounts.roles import Capability
from core.exceptions import DomainError
from warehouse.layout import TRANSFER_POINT_CODE
from warehouse.mode import WarehouseMode, require_mode
from warehouse.models import Location, Occupancy, RevisedPallet, RevisedPalletState


class CellStatus(models.TextChoices):
    FREE = "FREE", "Free"
    OCCUPIED = "OCCUPIED", "Occupied"
    BLOCKED = "BLOCKED", "Blocked"
    DOCK = "DOCK", "Transfer point"


class LayoutConflict(DomainError):
    code = "layout_inconsistent"
    default_message = "The warehouse layout or current placement is inconsistent."


class PlacementPalletUnavailable(DomainError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "placement_pallet_unavailable"
    default_message = "Select an inbound-staged pallet without an active placement."


class LayoutReadDenied(DomainError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "layout_read_denied"
    default_message = "Your role cannot access this warehouse information."


@dataclass(frozen=True)
class PalletSummary:
    code: str
    category_code: str
    description: str
    revision: int


@dataclass(frozen=True)
class ZoneSummary:
    code: str
    allowed_categories: list[str]
    occupied_slot_cap: int
    occupied: int
    racks: int


@dataclass(frozen=True)
class MapCell:
    code: str
    kind: str
    status: CellStatus
    zone: ZoneSummary | None
    pallet: PalletSummary | None
    maintenance_reason: str


@dataclass(frozen=True)
class Capacity:
    racks: int
    occupied: int
    free: int
    blocked: int
    usable: int
    utilization: float | None


@dataclass(frozen=True)
class WarehouseSnapshot:
    cells: list[MapCell]
    capacity: Capacity
    eligible_racks: list[str] | None


def _authorize_read(actor: User, *, eligibility: bool = False) -> None:
    current_actor = User.objects.filter(pk=actor.pk, is_active=True).first()
    if current_actor is None or (
        eligibility and not current_actor.has_capability(Capability.OPERATE_STOCK)
    ):
        raise LayoutReadDenied()


def _inbound_placement_pallets():
    """The approved inbound placement path is the only available choice at this milestone."""
    return RevisedPallet.objects.filter(state=RevisedPalletState.STAGED_IN).filter(
        ~Exists(Occupancy.objects.filter(pallet_id=OuterRef("pk"), ended_at__isnull=True))
    )


def placement_pallets(actor: User):
    require_mode(WarehouseMode.REVISED)
    _authorize_read(actor, eligibility=True)
    return _inbound_placement_pallets().order_by("code")


def _cell_status(location: Location) -> CellStatus:
    if not location.is_storage:
        if location.active_pallet_code or location.code != TRANSFER_POINT_CODE:
            raise LayoutConflict()
        return CellStatus.DOCK
    if location.zone is None or location.zone.warehouse_id != location.warehouse_id:
        raise LayoutConflict()
    if location.active_pallet_code:
        if location.is_blocked or location.pallet_state != RevisedPalletState.STORED:
            raise LayoutConflict()
        return CellStatus.OCCUPIED
    return CellStatus.BLOCKED if location.is_blocked else CellStatus.FREE


def _snapshot_rows(selected_code: str | None) -> list[Location]:
    locations = (
        Location.objects.filter(warehouse__revised_layout_enabled=True)
        .select_related("zone")
        .annotate(
            active_placement=FilteredRelation(
                "occupancies", condition=Q(occupancies__ended_at__isnull=True)
            ),
            active_pallet_code=F("active_placement__pallet__code"),
            pallet_category=F("active_placement__pallet__category_code"),
            pallet_description=F("active_placement__pallet__display_description"),
            pallet_state=F("active_placement__pallet__state"),
            pallet_revision=F("active_placement__pallet__revision"),
        )
        .order_by("row", "column")
    )
    if selected_code is not None:
        candidate = _inbound_placement_pallets().filter(code=selected_code).values("category_code")
        locations = locations.annotate(selected_category=Subquery(candidate))
    return list(locations)


def _capacity(counts: Counter) -> Capacity:
    occupied = counts[CellStatus.OCCUPIED]
    free = counts[CellStatus.FREE]
    blocked = counts[CellStatus.BLOCKED]
    usable = occupied + free
    return Capacity(
        occupied + free + blocked,
        occupied,
        free,
        blocked,
        usable,
        occupied / usable * 100 if usable else None,
    )


def _eligible_racks(cells: list[MapCell], category: str) -> list[str]:
    return [
        cell.code
        for cell in cells
        if cell.status == CellStatus.FREE
        and cell.zone is not None
        and category in cell.zone.allowed_categories
        and cell.zone.occupied < cell.zone.occupied_slot_cap
    ]


def warehouse_snapshot(actor: User, *, selected_code: str | None = None) -> WarehouseSnapshot:
    require_mode(WarehouseMode.REVISED)
    _authorize_read(actor, eligibility=selected_code is not None)
    # One SELECT supplies the cells, active occupants, policies and selected pallet category.
    rows = _snapshot_rows(selected_code)
    if len(rows) != 25:
        raise LayoutConflict()
    states = [_cell_status(row) for row in rows]
    counts = Counter(states)
    if counts[CellStatus.DOCK] != 1:
        raise LayoutConflict()

    rack_counts = Counter(row.zone_id for row in rows if row.is_storage)
    zone_occupied = Counter(
        row.zone_id for row, state in zip(rows, states, strict=True) if state == CellStatus.OCCUPIED
    )
    zones = {
        zone.pk: ZoneSummary(
            zone.code,
            zone.allowed_categories,
            zone.occupied_slot_cap,
            zone_occupied[zone.pk],
            rack_counts[zone.pk],
        )
        for zone in {row.zone for row in rows if row.zone_id is not None}
    }
    cells = [
        MapCell(
            row.code,
            row.kind,
            state,
            zones.get(row.zone_id),
            PalletSummary(
                row.active_pallet_code,
                row.pallet_category,
                row.pallet_description,
                row.pallet_revision,
            )
            if state == CellStatus.OCCUPIED
            else None,
            row.maintenance_reason,
        )
        for row, state in zip(rows, states, strict=True)
    ]
    eligible = None
    if selected_code is not None:
        category = rows[0].selected_category
        if not category:
            raise PlacementPalletUnavailable()
        eligible = _eligible_racks(cells, category)
    return WarehouseSnapshot(cells, _capacity(counts), eligible)

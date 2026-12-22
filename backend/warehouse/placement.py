"""Locked placement and outbound commands for revised pallets."""

from dataclasses import dataclass
from datetime import datetime
from sqlite3 import SQLITE_CONSTRAINT_UNIQUE
from typing import ClassVar

from django.db import IntegrityError, connection
from django.utils import timezone

from warehouse.calendar import warehouse_date
from warehouse.catalog_rules import text_value
from warehouse.layout import TRANSFER_POINT_CODE
from warehouse.models import (
    Location,
    LocationKind,
    Occupancy,
    PalletLine,
    RevisedMovement,
    RevisedMovementAction,
    RevisedPallet,
    RevisedPalletState,
    Shipment,
    Zone,
)
from warehouse.stock_operations import (
    MovementPosting,
    PalletCommand,
    StockEffects,
    StockRejected,
    Violation,
)

State = RevisedPalletState
Action = RevisedMovementAction


@dataclass(frozen=True)
class Placement:
    pallet: RevisedPallet | None
    active: Occupancy | None
    target: Location | None
    zone: Zone | None
    dock: Location
    occurred_at: datetime

    def violation(self, code: str, message: str) -> Violation:
        return Violation(code, message, self.pallet.pk if self.pallet else 0)


def _lock_placement(code: str, destination: str | None = None) -> Placement:
    pallet = RevisedPallet.objects.select_for_update().filter(code=code).first()
    active = (
        pallet.occupancies.filter(ended_at__isnull=True).select_related("location").first()
        if pallet
        else None
    )
    target_hint = (
        Location.objects.filter(code=destination, kind=LocationKind.STORAGE).first()
        if destination is not None
        else None
    )
    locations = [
        location for location in (active.location if active else None, target_hint) if location
    ]
    zones = {
        zone.pk: zone
        for zone in Zone.objects.select_for_update()
        .filter(pk__in={location.zone_id for location in locations})
        .order_by("pk")
    }
    racks = {
        rack.pk: rack
        for rack in Location.objects.select_for_update()
        .filter(pk__in={location.pk for location in locations})
        .order_by("pk")
    }
    target = racks.get(target_hint.pk) if target_hint else None
    # A1 is a fixed history endpoint. Staging does not reserve a slot at the dock.
    dock = Location.objects.select_related("warehouse").get(
        code=TRANSFER_POINT_CODE, kind=LocationKind.TRANSFER
    )
    return Placement(
        pallet, active, target, zones.get(target.zone_id) if target else None, dock, timezone.now()
    )


def _destination_violation(state: Placement) -> Violation | None:
    target = state.target
    zone = state.zone
    if target is None or zone is None or target.warehouse_id != state.dock.warehouse_id:
        return state.violation("invalid_destination_rack", "Choose a storage rack.")
    if zone.warehouse_id != target.warehouse_id:
        return state.violation("invalid_destination_rack", "Choose a storage rack.")
    if state.active and state.active.location_id == target.pk:
        return state.violation("same_rack", "Choose a different destination rack.")
    if target.is_blocked:
        return state.violation("destination_blocked", "The destination rack is blocked.")
    active = Occupancy.objects.filter(ended_at__isnull=True)
    if active.filter(location=target).exists():
        return state.violation("destination_occupied", "The destination rack is occupied.")
    if state.pallet.category_code not in zone.allowed_categories:
        return state.violation(
            "category_not_allowed", "The destination zone does not allow this pallet category."
        )
    adds_slot = not state.active or state.active.location.zone_id != zone.pk
    if active.filter(location__zone=zone).count() + adds_slot > zone.occupied_slot_cap:
        return state.violation(
            "zone_capacity_exceeded", "The destination zone has reached its occupied-slot cap."
        )
    return None


def _open_rack(state: Placement) -> None:
    try:
        Occupancy.objects.create(
            pallet=state.pallet, location=state.target, started_at=state.occurred_at
        )
    except IntegrityError as error:
        cause = error.__cause__
        diagnostics = getattr(cause, "diag", None)
        table = Occupancy._meta.db_table
        if connection.vendor == "postgresql" and getattr(diagnostics, "sqlstate", None) == "23505":
            constraint = diagnostics.constraint_name if diagnostics.table_name == table else None
        elif (
            connection.vendor == "sqlite"
            and getattr(cause, "sqlite_errorcode", None) == SQLITE_CONSTRAINT_UNIQUE
        ):
            constraint = {
                f"UNIQUE constraint failed: {table}.location_id": "one_active_pallet_per_rack",
                f"UNIQUE constraint failed: {table}.pallet_id": "one_active_rack_per_pallet",
            }.get(str(cause))
        else:
            constraint = None
        if constraint == "one_active_pallet_per_rack":
            raise StockRejected(
                state.violation("destination_occupied", "The destination rack is occupied.")
            ) from error
        if constraint == "one_active_rack_per_pallet":
            raise StockRejected(
                state.violation("pallet_already_placed", "The pallet already occupies a rack.")
            ) from error
        raise


def _close_rack(state: Placement) -> None:
    state.active.ended_at = state.occurred_at
    state.active.save(update_fields=["ended_at"])


def _move(
    state: Placement,
    *,
    action: Action,
    next_state: State,
    source: Location | None,
    destination: Location | None,
    receipt_id: int | None = None,
    shipment_id: int | None = None,
    reason: str | None = None,
    lot_deltas: tuple[tuple[int, int], ...] = (),
) -> StockEffects:
    pallet = state.pallet
    before = {
        "state": pallet.state,
        "revision": str(pallet.revision),
        "shipment_id": pallet.shipment_id,
        "location": source.code if source else None,
    }
    pallet.state = next_state
    pallet.revision += 1
    pallet.shipment_id = shipment_id if next_state in (State.STAGED_OUT, State.DISPATCHED) else None
    pallet.save(update_fields=["state", "revision", "shipment"])
    after = {
        "state": pallet.state,
        "revision": str(pallet.revision),
        "shipment_id": pallet.shipment_id,
        "location": destination.code if destination else None,
    }
    if reason is not None:
        after["reason"] = reason
    event = RevisedMovement(
        action=action,
        occurred_at=state.occurred_at,
        source=source,
        destination=destination,
        receipt_id=receipt_id,
        shipment_id=shipment_id,
    )
    return StockEffects(pallet, before, after, MovementPosting(event, lot_deltas))


@dataclass(frozen=True)
class PlacementCommand(PalletCommand):
    initial_state: ClassVar[State]

    def _current(self, state: Placement) -> Violation | None:
        pallet = state.pallet
        if pallet is None:
            return state.violation("pallet_not_found", "The pallet was not found.")
        if pallet.revision != self.expected_revision:
            return state.violation(
                "stale_pallet_revision", "The pallet changed. Refresh it and try again."
            )
        if pallet.state != self.initial_state:
            return state.violation(
                "invalid_pallet_state",
                f"This action requires a pallet in {self.initial_state.label.lower()}.",
            )
        if self.initial_state == State.STORED and state.active is None:
            return state.violation("source_mismatch", "The pallet has no active rack assignment.")
        if self.initial_state != State.STORED and state.active is not None:
            return state.violation("pallet_already_placed", "The pallet already occupies a rack.")
        return None

    def lock(self) -> Placement:
        return _lock_placement(self.code)


@dataclass(frozen=True)
class RackDestinationCommand(PlacementCommand):
    destination: str

    def __post_init__(self):
        super().__post_init__()
        object.__setattr__(
            self,
            "destination",
            text_value(self.destination, "destination rack", max_length=2).upper(),
        )

    def lock(self) -> Placement:
        return _lock_placement(self.code, self.destination)


@dataclass(frozen=True)
class LoadOperation(RackDestinationCommand):
    command_type: ClassVar[str] = "load"
    initial_state: ClassVar[State] = State.STAGED_IN

    @property
    def rules(self):
        return (self._current, _destination_violation)

    def apply(self, state: Placement, actor_id: int) -> StockEffects:
        _open_rack(state)
        return _move(
            state,
            action=Action.LOAD,
            next_state=State.STORED,
            source=state.dock,
            destination=state.target,
            receipt_id=state.pallet.receipt_id,
        )


def _source_violation(state: Placement, source: str) -> Violation | None:
    rack = state.active.location
    if rack.code != source or not rack.is_storage or rack.warehouse_id != state.dock.warehouse_id:
        return state.violation(
            "source_mismatch", "The pallet is no longer at the submitted source rack."
        )
    return None


@dataclass(frozen=True)
class TransferOperation(RackDestinationCommand):
    source: str
    command_type: ClassVar[str] = "transfer"
    initial_state: ClassVar[State] = State.STORED

    def __post_init__(self):
        super().__post_init__()
        object.__setattr__(
            self, "source", text_value(self.source, "source rack", max_length=2).upper()
        )

    def _source(self, state: Placement) -> Violation | None:
        return _source_violation(state, self.source)

    @property
    def rules(self):
        return (self._current, self._source, _destination_violation)

    def apply(self, state: Placement, actor_id: int) -> StockEffects:
        _close_rack(state)
        _open_rack(state)
        return _move(
            state,
            action=Action.TRANSFER,
            next_state=State.STORED,
            source=state.active.location,
            destination=state.target,
        )


@dataclass(frozen=True)
class UnloadOperation(PlacementCommand):
    source: str
    shipment_reference: str
    command_type: ClassVar[str] = "unload"
    initial_state: ClassVar[State] = State.STORED

    def __post_init__(self):
        super().__post_init__()
        object.__setattr__(
            self, "source", text_value(self.source, "source rack", max_length=2).upper()
        )
        object.__setattr__(
            self,
            "shipment_reference",
            text_value(self.shipment_reference, "shipment reference", max_length=64),
        )

    def _source(self, state: Placement) -> Violation | None:
        return _source_violation(state, self.source)

    @property
    def rules(self):
        return (self._current, self._source)

    def apply(self, state: Placement, actor_id: int) -> StockEffects:
        shipment, _ = Shipment.objects.get_or_create(reference=self.shipment_reference)
        _close_rack(state)
        return _move(
            state,
            action=Action.UNLOAD,
            next_state=State.STAGED_OUT,
            source=state.active.location,
            destination=state.dock,
            shipment_id=shipment.pk,
        )


@dataclass(frozen=True)
class ReturnOperation(RackDestinationCommand):
    reason: str
    command_type: ClassVar[str] = "return"
    initial_state: ClassVar[State] = State.STAGED_OUT

    def __post_init__(self):
        super().__post_init__()
        object.__setattr__(self, "reason", text_value(self.reason, "return reason", max_length=500))

    @property
    def rules(self):
        return (self._current, _destination_violation)

    def apply(self, state: Placement, actor_id: int) -> StockEffects:
        _open_rack(state)
        return _move(
            state,
            action=Action.RETURN,
            next_state=State.STORED,
            source=state.dock,
            destination=state.target,
            shipment_id=state.pallet.shipment_id,
            reason=self.reason,
        )


@dataclass(frozen=True)
class DispatchOperation(PlacementCommand):
    shipment_reference: str
    command_type: ClassVar[str] = "dispatch"
    initial_state: ClassVar[State] = State.STAGED_OUT

    def __post_init__(self):
        super().__post_init__()
        object.__setattr__(
            self,
            "shipment_reference",
            text_value(self.shipment_reference, "shipment reference", max_length=64),
        )

    def _shipment(self, state: Placement) -> Violation | None:
        if state.pallet.shipment.reference != self.shipment_reference:
            return state.violation(
                "shipment_reference_mismatch", "The shipment reference does not match this pallet."
            )
        local_date = warehouse_date(state.occurred_at, state.dock.warehouse.timezone)
        if PalletLine.objects.filter(
            pallet=state.pallet, units__gt=0, lot__expiry_date__lt=local_date
        ).exists():
            return state.violation("expired_shipment_lot", "A positive-quantity lot has expired.")
        return None

    @property
    def rules(self):
        return (self._current, self._shipment)

    def apply(self, state: Placement, actor_id: int) -> StockEffects:
        deltas = tuple(
            (lot_id, -units)
            for lot_id, units in state.pallet.lines.filter(units__gt=0)
            .order_by("lot_id")
            .values_list("lot_id", "units")
        )
        return _move(
            state,
            action=Action.DISPATCH,
            next_state=State.DISPATCHED,
            source=state.dock,
            destination=None,
            shipment_id=state.pallet.shipment_id,
            lot_deltas=deltas,
        )

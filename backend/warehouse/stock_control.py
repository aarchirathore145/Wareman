"""Revision-aware stock observations and adjustment decisions."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import ClassVar

from django.utils import timezone

from accounts.roles import Capability
from warehouse.catalog_rules import InvalidCatalogValue, text_value
from warehouse.models import (
    ON_HAND_PALLET_STATES,
    Adjustment,
    AdjustmentLine,
    AdjustmentStatus,
    CountLine,
    CountStatus,
    Lot,
    PalletLine,
    RevisedPallet,
    StockCount,
)
from warehouse.stock_operations import (
    BIGINT_MAX,
    AdjustmentPosting,
    PalletCommand,
    StockEffects,
    StockRejected,
    Violation,
    validate_bounded_integer,
)


@dataclass(frozen=True)
class LotQuantity:
    lot_id: int
    units: int


def _validated_lines(
    lines: tuple[LotQuantity, ...], validate_units: Callable[[int], None]
) -> tuple[LotQuantity, ...]:
    if not lines:
        raise InvalidCatalogValue("Provide at least one lot quantity.")
    for line in lines:
        validate_bounded_integer(line.lot_id, "lot identifier", 1)
        validate_units(line.units)
    if len({line.lot_id for line in lines}) != len(lines):
        raise InvalidCatalogValue("Enter each lot once.")
    return tuple(sorted(lines, key=lambda line: line.lot_id))


def _validate_observed_units(units: int) -> None:
    validate_bounded_integer(units, "quantity", 0)


def _validate_units_delta(units: int) -> None:
    validate_bounded_integer(units, "quantity", -BIGINT_MAX)
    if units == 0:
        raise InvalidCatalogValue("Enter a valid quantity.")


def _validated_count_lines(lines: tuple[LotQuantity, ...]) -> tuple[LotQuantity, ...]:
    return _validated_lines(lines, _validate_observed_units)


def _validated_adjustment_deltas(lines: tuple[LotQuantity, ...]) -> tuple[LotQuantity, ...]:
    return _validated_lines(lines, _validate_units_delta)


@dataclass(frozen=True)
class LockedControl:
    pallet: RevisedPallet | None
    count: StockCount | None = None
    adjustment: Adjustment | None = None

    def violation(self, code: str, message: str) -> Violation:
        subject = self.adjustment or self.count or self.pallet
        return Violation(
            code,
            message,
            subject.pk if subject else 0,
            subject._meta.model_name if subject else "revisedpallet",
        )


def _pallet(code: str) -> RevisedPallet | None:
    return RevisedPallet.objects.select_for_update().filter(code=code).first()


def _on_hand(state: LockedControl) -> Violation | None:
    if state.pallet is None:
        return state.violation("pallet_not_found", "The pallet was not found.")
    if state.pallet.state not in ON_HAND_PALLET_STATES:
        return state.violation("pallet_not_on_hand", "Only an on-hand pallet is eligible.")
    return None


def _revision(state: LockedControl, expected_revision: int) -> Violation | None:
    if state.pallet.revision != expected_revision:
        return state.violation(
            "stale_pallet_revision", "The pallet changed. Refresh it and try again."
        )
    return None


def _locked_count(pallet: RevisedPallet | None, count_id: int | None) -> StockCount | None:
    if pallet is None or count_id is None:
        return None
    return StockCount.objects.select_for_update().filter(pallet=pallet, pk=count_id).first()


def _validate_lots(state: LockedControl, lines: tuple[LotQuantity, ...]) -> Violation | None:
    valid = Lot.objects.filter(
        pk__in=[line.lot_id for line in lines],
        product__category_code=state.pallet.category_code,
    ).count()
    if valid != len(lines):
        return state.violation(
            "invalid_stock_lot", "Every lot must exist and match the pallet category."
        )
    return None


def adjusted_balances(
    current: Mapping[int, int], deltas: tuple[LotQuantity, ...]
) -> dict[int, int] | None:
    projected = {line.lot_id: current.get(line.lot_id, 0) + line.units for line in deltas}
    if not all(0 <= units <= BIGINT_MAX for units in projected.values()):
        return None
    return projected


def _projected_balances(state: LockedControl, deltas: tuple[LotQuantity, ...]) -> dict[int, int]:
    current = dict(state.pallet.lines.values_list("lot_id", "units"))
    projected = adjusted_balances(current, deltas)
    if projected is None:
        raise StockRejected(
            state.violation(
                "invalid_adjusted_balance",
                "The resulting lot balance would be negative or too large.",
            )
        )
    return projected


@dataclass(frozen=True)
class OpenCount(PalletCommand):
    command_type: ClassVar[str] = "open_stock_count"

    def lock(self) -> LockedControl:
        return LockedControl(_pallet(self.code))

    def _current(self, state: LockedControl) -> Violation | None:
        return _revision(state, self.expected_revision)

    @property
    def rules(self):
        return (_on_hand, self._current)

    def apply(self, state: LockedControl, actor_id: int) -> StockEffects:
        pallet = state.pallet
        count = StockCount.objects.create(
            pallet=pallet,
            opened_by_id=actor_id,
            pallet_revision=pallet.revision,
        )
        CountLine.objects.bulk_create(
            [
                CountLine(count=count, lot_id=lot_id, expected_units=units)
                for lot_id, units in pallet.lines.order_by("lot_id").values_list("lot_id", "units")
            ]
        )
        return StockEffects(
            pallet,
            {},
            {"status": count.status, "pallet_revision": str(count.pallet_revision)},
            subject=count,
        )


@dataclass(frozen=True)
class SubmitCount:
    code: str
    count_id: int
    lines: tuple[LotQuantity, ...]
    command_type: ClassVar[str] = "submit_stock_count"

    def __post_init__(self):
        object.__setattr__(self, "code", text_value(self.code, "pallet code", max_length=32))
        validate_bounded_integer(self.count_id, "count identifier", 1)
        object.__setattr__(self, "lines", _validated_count_lines(self.lines))

    def lock(self) -> LockedControl:
        pallet = _pallet(self.code)
        return LockedControl(pallet, _locked_count(pallet, self.count_id))

    def _open_count(self, state: LockedControl) -> Violation | None:
        count = state.count
        if count is None or count.status != CountStatus.OPEN:
            return state.violation("count_not_open", "Select an open count for this pallet.")
        expected = set(count.lines.values_list("lot_id", flat=True))
        if not expected.issubset({line.lot_id for line in self.lines}):
            return state.violation(
                "missing_count_observation",
                "Record an observation for every expected lot, including zero.",
            )
        return _validate_lots(state, self.lines)

    @property
    def rules(self):
        return (self._open_count,)

    def apply(self, state: LockedControl, actor_id: int) -> StockEffects:
        count = state.count
        for line in self.lines:
            CountLine.objects.update_or_create(
                count=count,
                lot_id=line.lot_id,
                defaults={"observed_units": line.units},
                create_defaults={"expected_units": 0, "observed_units": line.units},
            )
        count.status = CountStatus.SUBMITTED
        count.submitted_by_id = actor_id
        count.submitted_at = timezone.now()
        count.save(update_fields=["status", "submitted_by", "submitted_at"])
        return StockEffects(
            state.pallet, {"status": CountStatus.OPEN}, {"status": count.status}, subject=count
        )


@dataclass(frozen=True)
class RequestAdjustment(PalletCommand):
    reason: str
    lines: tuple[LotQuantity, ...]
    count_id: int | None = None
    command_type: ClassVar[str] = "request_adjustment"

    def __post_init__(self):
        super().__post_init__()
        object.__setattr__(
            self, "reason", text_value(self.reason, "adjustment reason", max_length=500)
        )
        object.__setattr__(self, "lines", _validated_adjustment_deltas(self.lines))
        if self.count_id is not None:
            validate_bounded_integer(self.count_id, "count identifier", 1)

    def lock(self) -> LockedControl:
        pallet = _pallet(self.code)
        return LockedControl(pallet, _locked_count(pallet, self.count_id))

    def _valid_request(self, state: LockedControl) -> Violation | None:
        if conflict := _revision(state, self.expected_revision):
            return conflict
        if self.count_id is not None and (
            state.count is None or state.count.status != CountStatus.SUBMITTED
        ):
            return state.violation(
                "invalid_linked_count", "Link a submitted count for this pallet."
            )
        return _validate_lots(state, self.lines)

    @property
    def rules(self):
        return (_on_hand, self._valid_request)

    def apply(self, state: LockedControl, actor_id: int) -> StockEffects:
        _projected_balances(state, self.lines)
        adjustment = Adjustment.objects.create(
            pallet=state.pallet,
            requester_id=actor_id,
            count=state.count,
            expected_revision=self.expected_revision,
            request_reason=self.reason,
        )
        AdjustmentLine.objects.bulk_create(
            [
                AdjustmentLine(adjustment=adjustment, lot_id=line.lot_id, units_delta=line.units)
                for line in self.lines
            ]
        )
        return StockEffects(
            state.pallet,
            {},
            {
                "status": adjustment.status,
                "reason": adjustment.request_reason,
                "count_id": str(adjustment.count_id) if adjustment.count_id else None,
            },
            subject=adjustment,
        )


@dataclass(frozen=True)
class ReviewAdjustment:
    code: str
    adjustment_id: int
    capability: ClassVar[Capability] = Capability.REVIEW_ADJUSTMENTS

    def __post_init__(self):
        object.__setattr__(self, "code", text_value(self.code, "pallet code", max_length=32))
        validate_bounded_integer(self.adjustment_id, "adjustment identifier", 1)

    def lock(self) -> LockedControl:
        pallet = _pallet(self.code)
        if pallet is None:
            return LockedControl(None)
        requests = Adjustment.objects.filter(pk=self.adjustment_id, pallet=pallet)
        count_id = requests.values_list("count_id", flat=True).first()
        count = _locked_count(pallet, count_id)
        return LockedControl(pallet, count, requests.select_for_update().first())

    def _pending(self, state: LockedControl) -> Violation | None:
        if state.adjustment is None or state.adjustment.status != AdjustmentStatus.PENDING:
            return state.violation(
                "adjustment_not_pending", "Select a pending adjustment for this pallet."
            )
        return None

    def _decision(
        self, state: LockedControl, actor_id: int, status: AdjustmentStatus, reason: str = ""
    ) -> dict:
        adjustment = state.adjustment
        adjustment.status = status
        adjustment.reviewer_id = actor_id
        adjustment.reviewed_at = timezone.now()
        adjustment.review_reason = reason
        adjustment.save(update_fields=["status", "reviewer", "reviewed_at", "review_reason"])
        return {"status": status, "reason": reason}


@dataclass(frozen=True)
class ApproveAdjustment(ReviewAdjustment):
    command_type: ClassVar[str] = "approve_adjustment"

    @property
    def rules(self):
        return (self._pending, _on_hand, self._fresh)

    def _fresh(self, state: LockedControl) -> Violation | None:
        adjustment = state.adjustment
        if conflict := _revision(state, adjustment.expected_revision):
            return conflict
        if adjustment.count_id is not None and (
            state.count is None
            or state.count.pk != adjustment.count_id
            or state.count.status != CountStatus.SUBMITTED
            or state.count.pallet_revision != state.pallet.revision
        ):
            return state.violation(
                "stale_linked_count",
                "The linked count is stale. Open a new count before requesting approval.",
            )
        return None

    def apply(self, state: LockedControl, actor_id: int) -> StockEffects:
        adjustment = state.adjustment
        if adjustment.requester_id == actor_id:
            raise StockRejected(
                state.violation(
                    "self_approval", "Another Administrator must approve this adjustment."
                )
            )
        deltas = tuple(
            LotQuantity(*line)
            for line in adjustment.lines.order_by("lot_id").values_list("lot_id", "units_delta")
        )
        if conflict := _validate_lots(state, deltas):
            raise StockRejected(conflict)
        projected = _projected_balances(state, deltas)
        pallet = state.pallet
        for lot_id, units in projected.items():
            PalletLine.objects.update_or_create(
                pallet=pallet, lot_id=lot_id, defaults={"units": units}
            )
        prior_revision = pallet.revision
        pallet.revision += 1
        pallet.save(update_fields=["revision"])
        result = self._decision(state, actor_id, AdjustmentStatus.APPROVED)
        return StockEffects(
            pallet,
            {"status": AdjustmentStatus.PENDING, "pallet_revision": str(prior_revision)},
            result | {"pallet_revision": str(pallet.revision)},
            subject=adjustment,
            adjustment_posting=AdjustmentPosting(
                adjustment, tuple((line.lot_id, line.units) for line in deltas)
            ),
        )


@dataclass(frozen=True)
class RejectAdjustment(ReviewAdjustment):
    reason: str
    command_type: ClassVar[str] = "reject_adjustment"

    def __post_init__(self):
        super().__post_init__()
        object.__setattr__(
            self, "reason", text_value(self.reason, "rejection reason", max_length=500)
        )

    @property
    def rules(self):
        return (self._pending,)

    def apply(self, state: LockedControl, actor_id: int) -> StockEffects:
        result = self._decision(state, actor_id, AdjustmentStatus.REJECTED, self.reason)
        return StockEffects(
            state.pallet, {"status": AdjustmentStatus.PENDING}, result, subject=state.adjustment
        )

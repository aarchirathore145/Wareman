import pytest

from warehouse.catalog_rules import InvalidCatalogValue
from warehouse.models import Adjustment, AdjustmentStatus, CountStatus, RevisedPallet, StockCount
from warehouse.stock_control import (
    ApproveAdjustment,
    LockedControl,
    LotQuantity,
    RequestAdjustment,
    SubmitCount,
    adjusted_balances,
)
from warehouse.stock_operations import BIGINT_MAX, StockRejected


def count_command(*lines):
    return SubmitCount("PALLET", 1, lines)


def adjustment_command(*lines):
    return RequestAdjustment("PALLET", 0, "Correct variance", lines)


def test_count_keeps_zero_and_canonicalizes_lot_order():
    assert count_command(LotQuantity(9, BIGINT_MAX), LotQuantity(2, 0)).lines == (
        LotQuantity(2, 0),
        LotQuantity(9, BIGINT_MAX),
    )


@pytest.mark.parametrize("units", [-1, BIGINT_MAX + 1, True, "2", 1.5])
def test_count_rejects_invalid_quantities(units):
    with pytest.raises(InvalidCatalogValue, match="valid quantity"):
        count_command(LotQuantity(1, units))


@pytest.mark.parametrize("units", [-BIGINT_MAX, -1, 1, BIGINT_MAX])
def test_adjustment_accepts_nonzero_signed_bounds(units):
    assert adjustment_command(LotQuantity(1, units)).lines == (LotQuantity(1, units),)


@pytest.mark.parametrize("units", [-BIGINT_MAX - 1, 0, BIGINT_MAX + 1, True, "-1"])
def test_adjustment_rejects_zero_and_invalid_deltas(units):
    with pytest.raises(InvalidCatalogValue, match="valid quantity"):
        adjustment_command(LotQuantity(1, units))


def test_adjustment_reports_a_zero_delta_before_a_repeated_lot():
    with pytest.raises(InvalidCatalogValue, match="valid quantity"):
        adjustment_command(LotQuantity(2, 0), LotQuantity(2, 5))


@pytest.mark.parametrize("command", [count_command, adjustment_command])
def test_commands_reject_repeated_lots(command):
    with pytest.raises(InvalidCatalogValue, match="Enter each lot once"):
        command(LotQuantity(1, 1), LotQuantity(1, 2))


@pytest.mark.parametrize("command", [count_command, adjustment_command])
def test_commands_require_at_least_one_lot(command):
    with pytest.raises(InvalidCatalogValue, match="at least one lot"):
        command()


def test_count_rejects_a_boolean_lot_identifier():
    with pytest.raises(InvalidCatalogValue, match="valid lot identifier"):
        count_command(LotQuantity(True, 1))


def test_adjustment_projects_bounds_and_new_lot_without_mutating_input():
    current = {1: 6, 2: BIGINT_MAX - 1, 4: 2}
    deltas = (LotQuantity(1, -6), LotQuantity(2, 1), LotQuantity(3, 5))

    assert adjusted_balances(current, deltas) == {1: 0, 2: BIGINT_MAX, 3: 5}
    assert current == {1: 6, 2: BIGINT_MAX - 1, 4: 2}


@pytest.mark.parametrize(
    ("current", "delta"),
    [({}, -1), ({1: 1}, -2), ({1: BIGINT_MAX}, 1)],
)
def test_adjustment_rejects_projected_underflow_and_overflow(current, delta):
    assert adjusted_balances(current, (LotQuantity(1, delta),)) is None


@pytest.mark.parametrize(
    ("pallet_state", "request_revision", "count_revision", "expected"),
    [
        ("STORED", 3, 3, None),
        ("DISPATCHED", 3, 3, "pallet_not_on_hand"),
        ("STAGED_OUT", 2, 3, "stale_pallet_revision"),
        ("STAGED_IN", 3, 2, "stale_linked_count"),
    ],
)
def test_approval_rules_use_current_lifecycle_and_both_revisions(
    pallet_state, request_revision, count_revision, expected
):
    pallet = RevisedPallet(pk=1, state=pallet_state, revision=3)
    linked_count = StockCount(pk=2, pallet_revision=count_revision, status=CountStatus.SUBMITTED)
    pending = Adjustment(
        pk=3, expected_revision=request_revision, count_id=2, status=AdjustmentStatus.PENDING
    )
    state = LockedControl(pallet, linked_count, pending)

    violation = None
    for rule in ApproveAdjustment("PALLET", 3).rules:
        violation = rule(state)
        if violation is not None:
            break
    assert (violation.code if violation else None) == expected


def test_self_approval_stops_before_loading_adjustment_lines():
    pending = Adjustment(pk=3, requester_id=7, status=AdjustmentStatus.PENDING)
    with pytest.raises(StockRejected) as error:
        ApproveAdjustment("PALLET", pending.pk).apply(LockedControl(None, adjustment=pending), 7)

    assert error.value.violation.code == "self_approval"
    assert error.value.violation.subject_id == pending.pk

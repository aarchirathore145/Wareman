from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from django.db import IntegrityError, connection

from accounts.roles import Role
from tests.test_placement import SHIPMENT, stage
from tests.test_receiving import receiving_product, revised_mode, run  # noqa: F401
from tests.test_receiving_races import competing_commands
from warehouse.calendar import warehouse_date
from warehouse.models import (
    Adjustment,
    AuditLog,
    Lot,
    PalletLine,
    RevisedMovement,
    Shipment,
    StockCount,
    StockLedgerEntry,
)
from warehouse.placement import DispatchOperation, LoadOperation, UnloadOperation
from warehouse.stock_control import (
    ApproveAdjustment,
    LotQuantity,
    OpenCount,
    RejectAdjustment,
    RequestAdjustment,
    SubmitCount,
)
from warehouse.stock_operations import StockWriteDenied

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)
ROOT = "/api/v1/stock-control/"


@pytest.fixture
def stocked(product, technician):
    return stage(technician, "COUNT-PALLET")


def request_adjustment(technician, pallet, *, delta=-2, count_id=None):
    lot = pallet.lines.first().lot
    result = run(
        technician,
        RequestAdjustment(
            pallet.code,
            pallet.revision,
            "Count difference",
            (LotQuantity(lot.pk, delta),),
            count_id,
        ),
    )
    assert not result.rejected, result.payload
    return Adjustment.objects.get(pk=result.payload["subject_id"])


def open_count(technician, pallet):
    result = run(technician, OpenCount(pallet.code, pallet.revision))
    return StockCount.objects.get(pk=result.payload["subject_id"])


def test_count_variance_new_lot_review_and_ledger_reconciliation(
    stocked, technician, admin, auditor, client_for
):
    pallet = stocked
    lot = pallet.lines.get().lot
    unexpected = Lot.objects.create(
        product=lot.product, lot_code="UNEXPECTED", expiry_date=lot.expiry_date
    )
    count = open_count(technician, pallet)
    assert (count.pallet_revision, count.lines.get().expected_units) == (2, 7)
    assert client_for(auditor).get(f"{ROOT}counts/").json()["count"] == 0
    assert run(
        technician, SubmitCount(pallet.code, count.pk, (LotQuantity(unexpected.pk, 3),))
    ).rejected
    result = run(
        technician,
        SubmitCount(
            pallet.code,
            count.pk,
            (
                LotQuantity(lot.pk, 0),
                LotQuantity(unexpected.pk, 3),
            ),
        ),
    )
    assert not result.rejected
    report = client_for(auditor).get(f"{ROOT}counts/").json()["results"][0]
    assert {line["lot_code"]: line["variance"] for line in report["lines"]} == {
        "LOT": "-7",
        "UNEXPECTED": "3",
    }
    assert pallet.lines.get().units == 7
    assert StockLedgerEntry.objects.count() == 1

    request = run(
        technician,
        RequestAdjustment(
            pallet.code,
            2,
            "Correct observed units",
            (LotQuantity(lot.pk, -7), LotQuantity(unexpected.pk, 3)),
            count.pk,
        ),
    )
    adjustment = Adjustment.objects.get(pk=request.payload["subject_id"])
    with pytest.raises(StockWriteDenied):
        run(technician, ApproveAdjustment(pallet.code, adjustment.pk))
    key = uuid4()
    accepted = run(admin, ApproveAdjustment(pallet.code, adjustment.pk), key)
    assert run(admin, ApproveAdjustment(pallet.code, adjustment.pk), key) == accepted
    pallet.refresh_from_db()
    assert pallet.revision == 3
    assert dict(pallet.lines.values_list("lot_id", "units")) == {lot.pk: 0, unexpected.pk: 3}
    assert dict(
        StockLedgerEntry.objects.filter(adjustment=adjustment).values_list("lot_id", "units_delta")
    ) == {
        lot.pk: -7,
        unexpected.pk: 3,
    }
    assert run(technician, LoadOperation(pallet.code, 3, "B1")).status_code == 200
    assert run(technician, UnloadOperation(pallet.code, 4, "B1", SHIPMENT)).status_code == 200
    assert run(technician, DispatchOperation(pallet.code, 5, SHIPMENT)).status_code == 200
    for identity in (lot.pk, unexpected.pk):
        assert (
            sum(
                StockLedgerEntry.objects.filter(pallet=pallet, lot_id=identity).values_list(
                    "units_delta", flat=True
                )
            )
            == 0
        )
    assert pallet.lines.get(lot=unexpected).units == 3
    assert (
        AuditLog.objects.filter(
            action="approve_adjustment", subject_type="adjustment", subject_id=adjustment.pk
        ).count()
        == 1
    )


def test_self_approval_and_stale_linked_revision(stocked, technician, admin):
    pallet = stocked
    lot = pallet.lines.get().lot
    count = open_count(technician, pallet)
    run(technician, SubmitCount(pallet.code, count.pk, (LotQuantity(lot.pk, 6),)))
    own = request_adjustment(admin, pallet)
    assert (
        run(admin, ApproveAdjustment(pallet.code, own.pk)).payload["error"]["code"]
        == "self_approval"
    )
    stale = request_adjustment(technician, pallet, count_id=count.pk)
    assert not run(
        admin, ApproveAdjustment(pallet.code, request_adjustment(technician, pallet).pk)
    ).rejected
    assert (
        run(admin, ApproveAdjustment(pallet.code, stale.pk)).payload["error"]["code"]
        == "stale_pallet_revision"
    )
    pallet.refresh_from_db()
    fresh = request_adjustment(technician, pallet, count_id=count.pk)
    assert (
        run(admin, ApproveAdjustment(pallet.code, fresh.pk)).payload["error"]["code"]
        == "stale_linked_count"
    )
    assert not run(admin, RejectAdjustment(pallet.code, fresh.pk, "Recount required")).rejected
    fresh.refresh_from_db()
    assert fresh.status == "rejected"
    assert fresh.review_reason == "Recount required"
    assert pallet.lines.get().units == 5
    assert not StockLedgerEntry.objects.filter(adjustment=fresh).exists()


@pytest.mark.parametrize("state", ["DRAFT", "VOID", "DISPATCHED"])
def test_lifecycle_guards_even_with_current_revision(stocked, technician, admin, state):
    adjustment = request_adjustment(technician, stocked)
    stocked.state = state
    if state == "DISPATCHED":
        stocked.shipment = Shipment.objects.create(reference="CLOSED")
    stocked.save(update_fields=["state", "shipment"])
    lot_id = stocked.lines.get().lot_id
    for actor, command in (
        (technician, OpenCount(stocked.code, stocked.revision)),
        (
            technician,
            RequestAdjustment(
                stocked.code, stocked.revision, "Correction", (LotQuantity(lot_id, 1),)
            ),
        ),
        (admin, ApproveAdjustment(stocked.code, adjustment.pk)),
    ):
        assert run(actor, command).payload["error"]["code"] == "pallet_not_on_hand"
    assert stocked.lines.get().units == 7
    assert not StockLedgerEntry.objects.filter(adjustment=adjustment).exists()


def test_adjustment_ledger_failure_rolls_back_decision_balance_and_audit(
    stocked, technician, admin, monkeypatch
):
    adjustment = request_adjustment(technician, stocked)
    key = uuid4()
    command = ApproveAdjustment(stocked.code, adjustment.pk)

    def fail(*args, **kwargs):
        raise IntegrityError("test ledger unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(StockLedgerEntry.objects, "bulk_create", fail)
        with pytest.raises(IntegrityError, match="test ledger unavailable"):
            run(admin, command, key)
    adjustment.refresh_from_db()
    assert adjustment.status == "pending" and stocked.lines.get().units == 7
    assert not AuditLog.objects.filter(action="approve_adjustment").exists()
    assert not run(admin, command, key).rejected


def test_invalid_delta_and_expiry_boundaries(stocked, technician, auditor, client_for, monkeypatch):
    lot = stocked.lines.get().lot
    bad = run(
        technician, RequestAdjustment(stocked.code, 2, "Exceeds stock", (LotQuantity(lot.pk, -8),))
    )
    assert bad.payload["error"]["code"] == "invalid_adjusted_balance"
    assert warehouse_date(datetime(2031, 1, 1, 19, tzinfo=UTC), "Asia/Kolkata") == date(2031, 1, 2)
    today = date(2031, 1, 2)
    monkeypatch.setattr("warehouse.stock_control_views.warehouse_date", lambda *args: today)
    for days, units in [(-1, 1), (0, 1), (30, 1), (31, 1), (-2, 0)]:
        dated_lot = Lot.objects.create(
            product=lot.product,
            lot_code=f"DATE-{days}",
            expiry_date=today + timedelta(days=days),
        )
        PalletLine.objects.create(pallet=stocked, lot=dated_lot, units=units)
    alerts = client_for(auditor).get(f"{ROOT}expiry/").json()["results"]
    assert {row["lot_code"]: row["status"] for row in alerts} == {
        "LOT": "expired",
        "DATE--1": "expired",
        "DATE-0": "upcoming",
        "DATE-30": "upcoming",
    }


@pytest.mark.parametrize("dispatch_first", [False, True])
def test_dispatch_and_adjustment_approval_serialize(
    stocked, technician, admin, monkeypatch, dispatch_first
):
    if connection.vendor != "postgresql":
        pytest.skip("Requires observed independent PostgreSQL lock waits.")
    run(technician, LoadOperation(stocked.code, 2, "B1"))
    run(technician, UnloadOperation(stocked.code, 3, "B1", SHIPMENT))
    stocked.refresh_from_db()
    adjustment = request_adjustment(technician, stocked)

    def dispatch():
        return run(technician, DispatchOperation(stocked.code, 4, SHIPMENT))

    def approve():
        return run(admin, ApproveAdjustment(stocked.code, adjustment.pk))

    one, two = competing_commands(
        monkeypatch,
        dispatch if dispatch_first else approve,
        approve if dispatch_first else dispatch,
    )
    assert not one.rejected and two.rejected
    adjustment.refresh_from_db()
    if dispatch_first:
        assert two.payload["error"]["code"] == "pallet_not_on_hand"
        assert adjustment.status == "pending"
    else:
        assert two.payload["error"]["code"] == "stale_pallet_revision"
        assert adjustment.status == "approved"
        assert not run(technician, DispatchOperation(stocked.code, 5, SHIPMENT)).rejected
    assert (
        sum(StockLedgerEntry.objects.filter(pallet=stocked).values_list("units_delta", flat=True))
        == 0
    )
    assert RevisedMovement.objects.filter(pallet=stocked, action="dispatch").count() == 1


def test_two_approvals_post_once(stocked, technician, admin, make_user, monkeypatch):
    if connection.vendor != "postgresql":
        pytest.skip("Requires observed independent PostgreSQL lock waits.")
    alternate = make_user(Role.ADMIN)
    adjustment = request_adjustment(technician, stocked)
    command = ApproveAdjustment(stocked.code, adjustment.pk)
    accepted, rejected = competing_commands(
        monkeypatch, lambda: run(admin, command), lambda: run(alternate, command)
    )
    assert not accepted.rejected
    assert rejected.payload["error"]["code"] == "adjustment_not_pending"
    assert StockLedgerEntry.objects.filter(adjustment=adjustment).count() == 1
    assert stocked.lines.get().units == 5

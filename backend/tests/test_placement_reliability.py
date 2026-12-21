from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
from django.db import IntegrityError, connection, connections, transaction
from rest_framework_simplejwt.exceptions import AuthenticationFailed

from accounts.sessions import issue_session, revoke_user_sessions
from tests.test_placement import SHIPMENT, stage
from tests.test_receiving import receiving_product, revised_mode, run  # noqa: F401
from tests.test_receiving_races import competing_commands
from tests.test_revised_layout_races import _wait_for_competing_write
from warehouse import stock_operations
from warehouse.layout_services import LayoutChangeConflict, block_rack, reopen_rack, update_zone
from warehouse.models import (
    AuditLog,
    Location,
    Occupancy,
    OperationRequest,
    RevisedMovement,
    StockLedgerEntry,
)
from warehouse.placement import DispatchOperation, LoadOperation, UnloadOperation
from warehouse.stock_operations import RequestKeyConflict

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)


@pytest.fixture
def staged_pallet(product, technician):
    return stage(technician, "RELIABILITY-PALLET")


@pytest.fixture(autouse=True)
def _postgresql():
    if connection.vendor != "postgresql":
        pytest.skip("Requires real PostgreSQL transaction and constraint semantics.")


@pytest.mark.parametrize(
    ("same_pallet", "destination", "cap", "reason"),
    [
        (False, "B1", 2, "destination_occupied"),
        (True, "C1", 2, "stale_pallet_revision"),
        (False, "C1", 1, "zone_capacity_exceeded"),
    ],
)
def test_competing_loads_respect_rack_pallet_and_zone_invariants(
    product,
    technician,
    admin,
    monkeypatch,
    same_pallet,
    destination,
    cap,
    reason,
):
    first = stage(technician, "RACE-FIRST")
    second = first if same_pallet else stage(technician, "RACE-SECOND")
    update_zone(admin, code="DEMO_NORTH", occupied_slot_cap=cap)
    accepted, rejected = competing_commands(
        monkeypatch,
        lambda: run(technician, LoadOperation(first.code, 2, "B1")),
        lambda: run(technician, LoadOperation(second.code, 2, destination)),
    )
    assert not accepted.rejected and rejected.payload["error"]["code"] == reason
    active = Occupancy.objects.get(ended_at__isnull=True)
    assert active.pallet_id == first.pk and active.location.code == "B1"
    assert RevisedMovement.objects.filter(action="load").count() == 1
    assert StockLedgerEntry.objects.count() == (1 if same_pallet else 2)
    assert AuditLog.objects.filter(action="load", outcome="rejected").count() == 1


def test_maintenance_wins_before_load(staged_pallet, technician, admin):
    rejection = _wait_for_competing_write(
        lambda: block_rack(admin, code="B1", reason="Inspection"),
        lambda: run(technician, LoadOperation(staged_pallet.code, 2, "B1")),
    )
    assert rejection.payload["error"]["code"] == "destination_blocked"
    assert Location.objects.get(code="B1").is_blocked
    assert not Occupancy.objects.exists()


@pytest.mark.parametrize("configuration", ["maintenance", "zone cap"])
def test_load_wins_before_invalidating_configuration(
    staged_pallet, technician, admin, monkeypatch, configuration
):
    def change_configuration():
        with pytest.raises(LayoutChangeConflict):
            if configuration == "maintenance":
                block_rack(admin, code="B1", reason="Inspection")
            else:
                update_zone(admin, code="DEMO_NORTH", occupied_slot_cap=0)

    accepted, _ = competing_commands(
        monkeypatch,
        lambda: run(technician, LoadOperation(staged_pallet.code, 2, "B1")),
        change_configuration,
    )
    assert not accepted.rejected
    assert not Location.objects.get(code="B1").is_blocked
    assert Occupancy.objects.get(ended_at__isnull=True).pallet_id == staged_pallet.pk


def test_zone_change_wins_before_load(staged_pallet, technician, admin):
    rejection = _wait_for_competing_write(
        lambda: update_zone(admin, code="DEMO_NORTH", occupied_slot_cap=0),
        lambda: run(technician, LoadOperation(staged_pallet.code, 2, "B1")),
    )
    assert rejection.payload["error"]["code"] == "zone_capacity_exceeded"
    assert not Occupancy.objects.exists()


def test_pending_rejection_cannot_reexecute_after_warehouse_changes(
    staged_pallet, technician, admin, monkeypatch
):
    block_rack(admin, code="B1", reason="Inspection")
    command = LoadOperation(staged_pallet.code, 2, "B1")
    key = uuid4()
    pending_committed = Event()
    release_original = Event()
    original = stock_operations._finalize_rejection

    def pause_first_finalize(*args):
        if not pending_committed.is_set():
            pending_committed.set()
            assert release_original.wait(10)
        return original(*args)

    def submit_in_thread():
        try:
            return run(technician, command, key)
        finally:
            connections.close_all()

    monkeypatch.setattr(stock_operations, "_finalize_rejection", pause_first_finalize)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(submit_in_thread)
        try:
            assert pending_committed.wait(5)
            claimed = OperationRequest.objects.get(request_key=key)
            assert claimed.status == "rejection_pending" and claimed.result_payload is None
            assert not AuditLog.objects.filter(action="load").exists()
            reopen_rack(admin, code="B1")
            with pytest.raises(RequestKeyConflict):
                run(technician, LoadOperation(staged_pallet.code, 2, "C1"), key)
            replay = run(technician, command, key)
            assert replay.payload["error"]["code"] == "destination_blocked"
            assert not Occupancy.objects.exists()
        finally:
            release_original.set()
        assert future.result(timeout=5) == replay

    reference = replay.payload["error"]["reference"]
    assert AuditLog.objects.get(public_reference=reference).reason_code == "destination_blocked"
    assert not run(technician, command).rejected
    assert Occupancy.objects.count() == 1
    assert AuditLog.objects.filter(action="load", outcome="rejected").count() == 1


def test_dispatch_parallel_retry_deducts_once_and_requires_live_session(
    staged_pallet, technician, monkeypatch
):
    assert not run(technician, LoadOperation(staged_pallet.code, 2, "B1")).rejected
    assert not run(technician, UnloadOperation(staged_pallet.code, 3, "B1", SHIPMENT)).rejected
    command = DispatchOperation(staged_pallet.code, 4, SHIPMENT)
    key = uuid4()
    session = issue_session(technician).access_token
    original, retry = competing_commands(
        monkeypatch,
        lambda: run(technician, command, key, session=session),
        lambda: run(technician, command, key, session=session),
    )
    assert original == retry and not original.rejected
    assert StockLedgerEntry.objects.filter(movement__action="dispatch", units_delta=-7).count() == 1
    assert RevisedMovement.objects.filter(action="dispatch").count() == 1
    revoke_user_sessions(technician)
    with pytest.raises(AuthenticationFailed):
        run(technician, command, key, session=session)


@pytest.mark.parametrize("failure", ["movement", "ledger"])
def test_dispatch_write_failures_roll_back_and_can_retry(
    staged_pallet, technician, monkeypatch, failure
):
    assert not run(technician, LoadOperation(staged_pallet.code, 2, "B1")).rejected
    assert not run(technician, UnloadOperation(staged_pallet.code, 3, "B1", SHIPMENT)).rejected
    command = DispatchOperation(staged_pallet.code, 4, SHIPMENT)
    key = uuid4()

    def fail(*args, **kwargs):
        raise IntegrityError("Synthetic storage failure")

    with monkeypatch.context() as injected:
        if failure == "movement":
            injected.setattr(RevisedMovement, "save", fail)
        else:
            injected.setattr(StockLedgerEntry.objects, "bulk_create", fail)
        with pytest.raises(IntegrityError, match="Synthetic storage failure"):
            run(technician, command, key)
    staged_pallet.refresh_from_db()
    assert staged_pallet.state == "STAGED_OUT" and staged_pallet.revision == 4
    assert list(StockLedgerEntry.objects.values_list("units_delta", flat=True)) == [7]
    assert not RevisedMovement.objects.filter(action="dispatch").exists()
    assert not AuditLog.objects.filter(action="dispatch").exists()
    assert OperationRequest.objects.get(request_key=key).status == "ready"
    assert not run(technician, command, key).rejected
    assert list(StockLedgerEntry.objects.order_by("pk").values_list("units_delta", flat=True)) == [
        7,
        -7,
    ]


def test_database_constraints_back_up_occupancy_and_ledger_invariants(staged_pallet, technician):
    assert not run(technician, LoadOperation(staged_pallet.code, 2, "B1")).rejected
    active = Occupancy.objects.get(ended_at__isnull=True)
    with pytest.raises(IntegrityError), transaction.atomic():
        Occupancy.objects.create(
            pallet=staged_pallet,
            location=Location.objects.get(code="C1"),
            started_at=active.started_at,
        )
    posting = StockLedgerEntry.objects.get()
    with pytest.raises(IntegrityError), transaction.atomic():
        StockLedgerEntry.objects.create(
            pallet=posting.pallet,
            movement=posting.movement,
            actor=technician,
            lot=posting.lot,
            units_delta=posting.units_delta,
        )
    assert Occupancy.objects.count() == StockLedgerEntry.objects.count() == 1

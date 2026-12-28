from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from django.db import connection, connections

from accounts.models import User
from accounts.roles import Role
from tests.test_receiving import (  # noqa: F401
    CATEGORY,
    CODE,
    RECEIPT,
    add_line,
    receiving_product,
    register,
    revised_mode,
    run,
)
from tests.test_revised_layout_races import _wait_for_competing_write
from warehouse import stock_operations
from warehouse.catalog_services import update_product
from warehouse.models import (
    AuditLog,
    Lot,
    OperationRequest,
    OperationStatus,
    Receipt,
    RevisedMovement,
    RevisedPallet,
    StockLedgerEntry,
)
from warehouse.receiving import ReceiveOperation, RegisterDraft, VoidDraft
from warehouse.stock_operations import StockWriteDenied

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)


@pytest.fixture(autouse=True)
def _postgresql():
    if connection.vendor != "postgresql":
        pytest.skip(
            "Requires independent PostgreSQL transactions and observed row or unique-index locks"
        )


def competing_commands(monkeypatch, first, second, *, pending=False):
    """Pause the first real command just before its outer attempt commits."""
    first_uncommitted = Event()
    release_first = Event()
    second_pid = Queue()
    original_success = stock_operations._succeed
    original_save = OperationRequest.save

    def pause():
        first_uncommitted.set()
        assert release_first.wait(10), "Test did not release the first transaction."

    def pause_success(*args, **kwargs):
        outcome = original_success(*args, **kwargs)
        if not first_uncommitted.is_set():
            pause()
        return outcome

    def pause_pending(self, *args, **kwargs):
        original_save(self, *args, **kwargs)
        if self.status == OperationStatus.REJECTION_PENDING and not first_uncommitted.is_set():
            pause()

    if pending:
        monkeypatch.setattr(OperationRequest, "save", pause_pending)
    else:
        monkeypatch.setattr(stock_operations, "_succeed", pause_success)

    def call(command, pid_queue=None):
        try:
            if pid_queue is not None:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    pid_queue.put(cursor.fetchone()[0])
            return command()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        primary = pool.submit(call, first)
        try:
            assert first_uncommitted.wait(5), "The first attempt did not reach its commit boundary."
            competitor = pool.submit(call, second, second_pid)
            pid = second_pid.get(timeout=5)
            deadline = monotonic() + 5
            with connection.cursor() as cursor:
                while monotonic() < deadline:
                    cursor.execute("SELECT pg_blocking_pids(%s)", [pid])
                    if cursor.fetchone()[0]:
                        break
                    if competitor.done():
                        pytest.fail(
                            "The second command completed without waiting on a database lock."
                        )
                    sleep(0.01)
                else:
                    pytest.fail("The second command never reached a database lock wait.")
        finally:
            release_first.set()
        return primary.result(timeout=5), competitor.result(timeout=5)


@pytest.mark.parametrize("same_key", [True, False])
def test_concurrent_confirmations_post_once(product, technician, monkeypatch, same_key):
    register(technician)
    add_line(technician)
    first_key = uuid4()
    second_key = first_key if same_key else uuid4()
    command = ReceiveOperation(CODE, 1, RECEIPT)
    first, second = competing_commands(
        monkeypatch,
        lambda: run(technician, command, first_key),
        lambda: run(technician, command, second_key),
    )
    assert not first.rejected
    if same_key:
        assert first == second
    else:
        assert second.payload["error"]["code"] == "pallet_not_draft"
    assert RevisedMovement.objects.count() == StockLedgerEntry.objects.count() == 1
    assert AuditLog.objects.filter(action="receive", outcome="succeeded").count() == 1


def test_concurrent_rejected_submissions_share_one_terminal_outcome(
    product, technician, monkeypatch
):
    register(technician)
    key = uuid4()
    command = ReceiveOperation(CODE, 0, RECEIPT)
    first, second = competing_commands(
        monkeypatch,
        lambda: run(technician, command, key),
        lambda: run(technician, command, key),
        pending=True,
    )
    assert first == second and first.payload["error"]["code"] == "empty_pallet"
    assert AuditLog.objects.filter(action="receive", outcome="rejected").count() == 1
    assert not RevisedMovement.objects.exists()


@pytest.mark.parametrize("competitor", ["edit", "void"])
def test_finalized_receipt_cannot_be_edited_or_voided(product, technician, monkeypatch, competitor):
    pallet = register(technician)
    add_line(technician)

    def first():
        return run(technician, ReceiveOperation(CODE, 1, RECEIPT))

    def second():
        if competitor == "edit":
            return add_line(technician, revision=1, lot="OTHER")
        return run(technician, VoidDraft(CODE, 1, "Cancelled"))

    accepted, rejected = competing_commands(monkeypatch, first, second)
    assert not accepted.rejected and rejected.payload["error"]["code"] == "pallet_not_draft"
    assert pallet.lines.count() == 1 and not Lot.objects.filter(lot_code="OTHER").exists()
    assert StockLedgerEntry.objects.get().units_delta == 7


def test_product_deactivation_serializes_with_receiving(product, technician, admin):
    register(technician)
    add_line(technician)
    rejection = _wait_for_competing_write(
        lambda: update_product(admin, product_id=product.pk, is_active=False),
        lambda: run(technician, ReceiveOperation(CODE, 1, RECEIPT)),
    )
    assert rejection.payload["error"]["code"] == "invalid_receipt_lot"
    assert not RevisedMovement.objects.exists()
    assert RevisedPallet.objects.get(code=CODE).state == "DRAFT"


def test_simultaneous_lot_creation_uses_one_product_scoped_identity(
    product, technician, monkeypatch
):
    first = register(technician)
    second = register(technician, "R-102")
    one, two = competing_commands(
        monkeypatch,
        lambda: add_line(technician, code=first.code),
        lambda: add_line(technician, code=second.code),
    )
    assert not one.rejected and not two.rejected
    assert Lot.objects.filter(product=product, lot_code="LOT").count() == 1
    assert first.lines.get().lot_id == second.lines.get().lot_id


@pytest.mark.parametrize("distinct_codes", [True, False])
def test_concurrent_registration_arbitrates_reference_and_pallet_identity(
    revised, technician, monkeypatch, distinct_codes
):
    first, second = competing_commands(
        monkeypatch,
        lambda: run(technician, RegisterDraft(CODE, RECEIPT, CATEGORY)),
        lambda: run(
            technician, RegisterDraft("R-102" if distinct_codes else CODE, RECEIPT, CATEGORY)
        ),
    )
    assert not first.rejected and second.rejected != distinct_codes
    assert Receipt.objects.count() == 1
    assert RevisedPallet.objects.count() == (2 if distinct_codes else 1)
    if not distinct_codes:
        assert second.payload["error"]["code"] == "pallet_code_reserved"


def test_permission_is_rechecked_after_request_lock_wait(revised, technician):
    command = RegisterDraft(CODE, RECEIPT, CATEGORY)
    key = uuid4()
    assert not run(technician, command, key).rejected

    def revoke_access():
        OperationRequest.objects.select_for_update().get(request_key=key)
        User.objects.filter(pk=technician.pk).update(role=Role.AUDITOR)

    def attempt_replay():
        with pytest.raises(StockWriteDenied):
            run(technician, command, key)

    _wait_for_competing_write(revoke_access, attempt_replay)
    assert AuditLog.objects.filter(action="register_draft").count() == 1

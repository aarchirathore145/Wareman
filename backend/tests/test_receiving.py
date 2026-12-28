from datetime import date
from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction
from rest_framework_simplejwt.exceptions import AuthenticationFailed

from accounts.models import User
from accounts.roles import Role
from accounts.sessions import issue_session, revoke_user_sessions
from warehouse import stock_operations
from warehouse.catalog_selectors import search_stock
from warehouse.mode import enable_revised_layout
from warehouse.models import (
    AuditLog,
    Lot,
    Movement,
    Occupancy,
    OperationRequest,
    OperationStatus,
    PalletLine,
    Product,
    Receipt,
    RevisedMovement,
    RevisedPallet,
    StockLedgerEntry,
)
from warehouse.receiving import EditDraftLine, ReceiveOperation, RegisterDraft
from warehouse.stock_operations import RequestKeyConflict, StockWriteDenied, execute_stock_operation

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)
ROOT = "/api/v1/dock/"
CATEGORY = "DEMO_GENERAL"
CODE = "R-101"
RECEIPT = "IN-101"


@pytest.fixture(name="revised")
def revised_mode():
    enable_revised_layout()


@pytest.fixture(name="product")
def receiving_product(revised):
    return Product.objects.create(
        sku="PART", category_code=CATEGORY, display_name="Part", tracks_expiry=True
    )


def run(user, command, key=None, session=None):
    return execute_stock_operation(command, actor=user, request_key=key or uuid4(), session=session)


def register(user, code=CODE, receipt=RECEIPT):
    assert not run(user, RegisterDraft(code, receipt, CATEGORY)).rejected
    return RevisedPallet.objects.get(code=code)


def add_line(user, revision=0, code=CODE, sku="PART", lot="LOT", units=7, expiry=date(2031, 1, 1)):
    return run(user, EditDraftLine(code, revision, sku, lot, units, expiry))


def post(api, endpoint, **data):
    return api.post(f"{ROOT}{endpoint}/", {"request_key": str(uuid4()), **data}, format="json")


def test_registration_reserves_codes_and_shares_paperwork(revised, technician, admin, client_for):
    api = client_for(technician)
    created = post(
        api, "drafts", code="  R-101 ", receipt_reference=RECEIPT, category_code=" demo_general "
    )
    assert created.status_code == 200
    assert created.json()["state"] == "DRAFT"
    assert register(admin, "R-102").receipt_id == RevisedPallet.objects.get(code=CODE).receipt_id
    rejected = post(api, "drafts", code=CODE, receipt_reference="DISCARD", category_code=CATEGORY)
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "pallet_code_reserved"
    assert not Receipt.objects.filter(reference="DISCARD").exists()
    assert Receipt.objects.count() == 1 and RevisedPallet.objects.count() == 2
    assert not Occupancy.objects.exists() and not StockLedgerEntry.objects.exists()
    assert not Movement.objects.exists() and not RevisedMovement.objects.exists()


@pytest.mark.parametrize("units", ["0", "-1", "1.5", "bad", "9223372036854775808", 7, True])
def test_invalid_quantity_is_a_validation_error(product, technician, client_for, units):
    register(technician)
    response = post(
        client_for(technician),
        "draft-lines",
        code=CODE,
        expected_revision="0",
        sku=product.sku,
        lot_code="LOT",
        units=units,
        expiry_date="2031-01-01",
    )
    assert response.status_code == 400, response.content
    assert "units" in response.json()["error"]["fields"]
    assert not PalletLine.objects.exists()


@pytest.mark.parametrize("problem", ["missing expiry", "existing expiry", "inactive", "category"])
def test_draft_line_eligibility(product, technician, problem):
    register(technician)
    expiry = None if problem == "missing expiry" else date(2031, 1, 1)
    if problem == "existing expiry":
        Lot.objects.create(product=product, lot_code="LOT", expiry_date=date(2032, 1, 1))
    if problem == "inactive":
        Product.objects.filter(pk=product.pk).update(is_active=False)
    if problem == "category":
        Product.objects.filter(pk=product.pk).update(category_code="OTHER")
    outcome = add_line(technician, expiry=expiry)
    assert outcome.payload["error"]["code"] == "invalid_receipt_lot"
    assert not PalletLine.objects.exists()
    assert RevisedPallet.objects.get(code=CODE).revision == 0


def test_receive_replay_posts_exact_quantities_and_updates_reads(product, technician, client_for):
    pallet = register(technician)
    assert not add_line(technician, units=9007199254740993).rejected
    first = pallet.lines.get()
    edited = run(
        technician, EditDraftLine(CODE, 1, product.sku, "LOT-2", 9, date(2031, 2, 1), first.pk)
    )
    assert edited.payload["revision"] == "2"
    assert not add_line(technician, revision=2, units=9007199254740993).rejected
    assert sorted(row["on_hand_units"] for row in search_stock(CODE)) == [0, 0]
    assert not StockLedgerEntry.objects.exists()

    api = client_for(technician)
    key = uuid4()
    body = {
        "request_key": str(key),
        "code": CODE,
        "expected_revision": "3",
        "receipt_reference": RECEIPT,
    }
    response = api.post(f"{ROOT}receive/", body, format="json")
    assert response.status_code == 200
    assert api.post(f"{ROOT}receive/", body, format="json").json() == response.json()
    assert (
        api.post(f"{ROOT}receive/", body | {"expected_revision": "4"}, format="json").status_code
        == 409
    )
    pallet.refresh_from_db()
    assert (pallet.state, pallet.revision) == ("STAGED_IN", 4)
    movement = RevisedMovement.objects.get()
    assert (
        movement.actor_id,
        movement.source_id,
        movement.destination.code,
        movement.receipt_id,
    ) == (
        technician.pk,
        None,
        "A1",
        pallet.receipt_id,
    )
    assert sorted(movement.stockledgerentry_set.values_list("units_delta", flat=True)) == [
        9,
        9007199254740993,
    ]
    assert AuditLog.objects.filter(action="receive", outcome="succeeded").count() == 1
    assert not Occupancy.objects.exists()
    inbound = api.get(f"{ROOT}queues/", {"queue": "inbound"}).json()
    assert [row["code"] for row in inbound] == [CODE]
    assert {line["units"] for line in inbound[0]["lines"]} == {"9", "9007199254740993"}
    assert api.get("/api/v1/warehouse/placement-pallets/").json()[0]["code"] == CODE


def test_rejected_replay_after_state_change_requires_new_key(product, technician):
    register(technician)
    key = uuid4()
    command = ReceiveOperation(CODE, 0, RECEIPT)
    rejection = run(technician, command, key)
    assert rejection.payload["error"]["code"] == "empty_pallet"
    ref = rejection.payload["error"]["reference"]
    audit = AuditLog.objects.get(public_reference=ref)
    assert audit.reason_code == "empty_pallet" and audit.actor_id == technician.pk
    assert not add_line(technician).rejected
    assert run(technician, command, key) == rejection
    with pytest.raises(RequestKeyConflict):
        run(technician, ReceiveOperation(CODE, 1, RECEIPT), key)
    assert run(technician, command).payload["error"]["code"] == "stale_pallet_revision"
    assert not run(technician, ReceiveOperation(CODE, 1, RECEIPT)).rejected
    assert RevisedMovement.objects.count() == 1


def test_void_retains_identity_lines_and_reference(product, technician, client_for):
    pallet = register(technician)
    add_line(technician)
    api = client_for(technician)
    assert post(api, "void", code=CODE, expected_revision="1", reason=" ").status_code == 400
    result = post(api, "void", code=CODE, expected_revision="1", reason="Delivery cancelled")
    assert result.status_code == 200
    pallet.refresh_from_db()
    assert (pallet.state, pallet.revision, pallet.receipt.reference) == ("VOID", 2, RECEIPT)
    assert pallet.lines.get().units == 7
    assert api.get(f"{ROOT}queues/", {"queue": "draft"}).json() == []
    assert next(iter(search_stock(CODE)))["on_hand_units"] == 0
    assert run(technician, ReceiveOperation(CODE, 2, RECEIPT)).rejected
    assert AuditLog.objects.get(action="void_draft").after["reason"] == "Delivery cancelled"
    assert not StockLedgerEntry.objects.exists()


def test_mode_permissions_and_current_session(revised, technician, auditor, client_for):
    assert client_for(auditor).get(f"{ROOT}queues/", {"queue": "draft"}).status_code == 403
    for queue in ("inbound", "outbound"):
        assert client_for(auditor).get(f"{ROOT}queues/", {"queue": queue}).status_code == 200
    assert (
        post(
            client_for(auditor),
            "drafts",
            code=CODE,
            category_code=CATEGORY,
            receipt_reference=RECEIPT,
        ).status_code
        == 403
    )
    command = RegisterDraft(CODE, RECEIPT, CATEGORY)
    with pytest.raises(StockWriteDenied):
        run(auditor, command)
    token = issue_session(technician).access_token
    key = uuid4()
    assert not run(technician, command, key, session=token).rejected
    revoke_user_sessions(technician)

    with pytest.raises(AuthenticationFailed):
        run(technician, command, key, session=token)
    User.objects.filter(pk=technician.pk).update(role=Role.AUDITOR)
    with pytest.raises(StockWriteDenied):
        run(technician, command, key)
    User.objects.filter(pk=technician.pk).update(role=Role.TECHNICIAN, is_active=False)
    with pytest.raises(StockWriteDenied):
        run(technician, command, key)


def test_legacy_fence_and_outer_transaction_requirement(technician, client_for):
    api = client_for(technician)
    assert (
        post(
            api, "drafts", code=CODE, category_code=CATEGORY, receipt_reference=RECEIPT
        ).status_code
        == 404
    )
    assert api.get(f"{ROOT}queues/", {"queue": "inbound"}).status_code == 404
    with transaction.atomic(), pytest.raises(RuntimeError, match="autocommit"):
        run(technician, RegisterDraft(CODE, RECEIPT, CATEGORY))
    assert not OperationRequest.objects.exists()


@pytest.mark.parametrize("target", ["movement", "ledger", "audit", "outcome"])
def test_unexpected_persistence_failure_rolls_back_then_same_key_recovers(
    product, technician, monkeypatch, target
):
    pallet = register(technician)
    add_line(technician)
    key = uuid4()
    command = ReceiveOperation(CODE, 1, RECEIPT)

    def fail(*args, **kwargs):
        raise IntegrityError("synthetic persistence failure")

    original_save = OperationRequest.save

    def fail_success(self, *args, **kwargs):
        if self.status == OperationStatus.SUCCEEDED:
            fail()
        return original_save(self, *args, **kwargs)

    with monkeypatch.context() as injected:
        match target:
            case "movement":
                injected.setattr(RevisedMovement, "save", fail)
            case "ledger":
                injected.setattr(StockLedgerEntry.objects, "bulk_create", fail)
            case "audit":
                injected.setattr(AuditLog.objects, "create", fail)
            case "outcome":
                injected.setattr(OperationRequest, "save", fail_success)
        with pytest.raises(IntegrityError, match="synthetic persistence failure"):
            run(technician, command, key)
    pallet.refresh_from_db()
    assert (pallet.state, pallet.revision) == ("DRAFT", 1)
    request = OperationRequest.objects.get(request_key=key)
    assert request.status == OperationStatus.READY and request.result_payload is None
    assert not RevisedMovement.objects.exists() and not StockLedgerEntry.objects.exists()
    assert not AuditLog.objects.filter(action="receive").exists()
    assert not run(technician, command, key).rejected
    assert RevisedMovement.objects.count() == StockLedgerEntry.objects.count() == 1


@pytest.mark.parametrize("failure", ["audit", "outcome"])
def test_interrupted_rejection_is_finalized_once_without_reevaluation(
    product, technician, monkeypatch, failure
):
    register(technician)
    command = ReceiveOperation(CODE, 0, RECEIPT)
    key = uuid4()

    def fail(**kwargs):
        raise IntegrityError("synthetic rejection audit failure")

    original_save = OperationRequest.save

    def fail_terminal_save(self, *args, **kwargs):
        if self.status == OperationStatus.REJECTED:
            raise IntegrityError("synthetic rejection outcome failure")
        return original_save(self, *args, **kwargs)

    with monkeypatch.context() as injected:
        if failure == "audit":
            injected.setattr(AuditLog.objects, "create", fail)
        else:
            injected.setattr(OperationRequest, "save", fail_terminal_save)
        with pytest.raises(IntegrityError, match="synthetic rejection"):
            run(technician, command, key)
    request = OperationRequest.objects.get(request_key=key)
    assert request.status == OperationStatus.REJECTION_PENDING and request.result_payload is None
    assert not AuditLog.objects.filter(action="receive").exists()
    assert not add_line(technician).rejected

    def unexpected_attempt(*args, **kwargs):
        pytest.fail("A pending request must not execute stock logic again.")

    monkeypatch.setattr(stock_operations, "_succeed", unexpected_attempt)
    recovered = run(technician, command, key)
    assert recovered.payload["error"]["code"] == "empty_pallet"
    assert run(technician, command, key) == recovered
    assert AuditLog.objects.filter(action="receive", outcome="rejected").count() == 1

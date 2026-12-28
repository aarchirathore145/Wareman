from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction

from tests.test_receiving import (
    CATEGORY,
    RECEIPT,
    add_line,
    receiving_product,  # noqa: F401
    register,
    revised_mode,  # noqa: F401
    run,
)
from warehouse.catalog_selectors import pallet_contents
from warehouse.layout_services import block_rack, update_zone
from warehouse.models import (
    AuditLog,
    Lot,
    Movement,
    Occupancy,
    RevisedMovement,
    RevisedPallet,
    StockLedgerEntry,
)
from warehouse.placement import DispatchOperation, LoadOperation, TransferOperation, UnloadOperation
from warehouse.receiving import ReceiveOperation

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)
ROOT = "/api/v1/stock/"
SHIPMENT = "SHIP-101"


def stage(actor, code, units=7, lot="LOT", expiry=date(2031, 1, 1)):
    register(actor, code)
    assert not add_line(actor, code=code, lot=lot, units=units, expiry=expiry).rejected
    assert not run(actor, ReceiveOperation(code, 1, RECEIPT)).rejected
    return RevisedPallet.objects.get(code=code)


@pytest.fixture
def staged_pallet(product, technician):
    return stage(technician, "PLACE-1")


def confirm(api, action, pallet, revision, **data):
    return api.post(
        f"{ROOT}{action}/",
        {
            "request_key": str(uuid4()),
            "code": pallet.code,
            "expected_revision": str(revision),
            **data,
        },
        format="json",
    )


def test_full_physical_lifecycle_preserves_history_and_posts_dispatch_once(
    staged_pallet,
    technician,
    admin,
    auditor,
    client_for,
):
    api = client_for(technician)
    pallet = staged_pallet
    assert confirm(api, "load", pallet, 2, destination="B1").status_code == 200
    assert confirm(api, "transfer", pallet, 3, source="B1", destination="C1").status_code == 200
    assert confirm(api, "transfer", pallet, 4, source="C1", destination="B4").status_code == 200
    assert (
        confirm(api, "unload", pallet, 5, source="B4", shipment_reference=SHIPMENT).status_code
        == 200
    )
    outbound = client_for(auditor).get("/api/v1/dock/queues/", {"queue": "outbound"}).json()
    assert [(row["code"], row["shipment_reference"]) for row in outbound] == [
        (pallet.code, SHIPMENT)
    ]
    assert pallet_contents(pallet.code)["lines"][0]["on_hand_units"] == 7
    assert (
        confirm(
            client_for(admin), "return", pallet, 6, destination="B4", reason="Carrier cancelled"
        ).status_code
        == 200
    )
    pallet.refresh_from_db()
    assert pallet.shipment_id is None and pallet.state == "STORED"
    assert AuditLog.objects.get(action="return").after["reason"] == "Carrier cancelled"
    assert (
        confirm(api, "unload", pallet, 7, source="B4", shipment_reference=SHIPMENT).status_code
        == 200
    )
    key = uuid4()
    body = {
        "request_key": str(key),
        "code": pallet.code,
        "expected_revision": "8",
        "shipment_reference": SHIPMENT,
    }
    response = api.post(f"{ROOT}dispatch/", body, format="json")
    assert response.status_code == 200
    assert api.post(f"{ROOT}dispatch/", body, format="json").json() == response.json()
    assert api.get("/api/v1/dock/queues/", {"queue": "outbound"}).json() == []
    assert not Occupancy.objects.filter(pallet=pallet, ended_at__isnull=True).exists()
    history = pallet_contents(pallet.code)
    assert history["lines"][0]["units"] == 7
    assert history["lines"][0]["on_hand_units"] == 0
    assert history["shipment_reference"] == SHIPMENT
    assert list(StockLedgerEntry.objects.order_by("pk").values_list("units_delta", flat=True)) == [
        7,
        -7,
    ]
    dispatch = RevisedMovement.objects.get(pallet=pallet, action="dispatch")
    entry = StockLedgerEntry.objects.get(movement=dispatch)
    assert entry.pallet_id == pallet.pk
    assert entry.lot_id == pallet.lines.get().lot_id
    assert entry.units_delta == -7
    assert list(
        RevisedMovement.objects.order_by("pk").values_list(
            "action",
            "source__code",
            "destination__code",
            "receipt__reference",
            "shipment__reference",
        )
    ) == [
        ("receive", None, "A1", RECEIPT, None),
        ("load", "A1", "B1", RECEIPT, None),
        ("transfer", "B1", "C1", None, None),
        ("transfer", "C1", "B4", None, None),
        ("unload", "B4", "A1", None, SHIPMENT),
        ("return", "A1", "B4", None, SHIPMENT),
        ("unload", "B4", "A1", None, SHIPMENT),
        ("dispatch", "A1", None, None, SHIPMENT),
    ]
    assert not Movement.objects.exists()


def test_placement_validates_sources_targets_revisions_and_capacity(
    staged_pallet, technician, admin
):
    code = staged_pallet.code
    block_rack(admin, code="B1", reason="Inspection")
    other = stage(technician, "PLACE-2")
    assert not run(technician, LoadOperation(other.code, 2, "C1")).rejected
    update_zone(admin, code="DEMO_NORTH", occupied_slot_cap=2)
    for rack, reason in (
        ("A1", "invalid_destination_rack"),
        ("B1", "destination_blocked"),
        ("C1", "destination_occupied"),
        ("B2", "stale_pallet_revision"),
    ):
        revision = 1 if rack == "B2" else 2
        assert (
            run(technician, LoadOperation(code, revision, rack)).payload["error"]["code"] == reason
        )
    assert not run(technician, LoadOperation(code, 2, "B2")).rejected
    assert (
        run(technician, TransferOperation(code, 3, "B2", "C1")).payload["error"]["code"]
        == "source_mismatch"
    )
    assert (
        run(technician, TransferOperation(code, 3, "B2", "B2")).payload["error"]["code"]
        == "same_rack"
    )
    assert not run(technician, TransferOperation(code, 3, "C2", "B2")).rejected
    update_zone(admin, code="DEMO_SOUTH", allowed_categories=["OTHER"], occupied_slot_cap=1)
    assert (
        run(technician, TransferOperation(code, 4, "B4", "C2")).payload["error"]["code"]
        == "category_not_allowed"
    )
    update_zone(admin, code="DEMO_SOUTH", allowed_categories=[CATEGORY], occupied_slot_cap=0)
    assert (
        run(technician, TransferOperation(code, 4, "B4", "C2")).payload["error"]["code"]
        == "zone_capacity_exceeded"
    )
    assert Occupancy.objects.get(pallet=staged_pallet, ended_at__isnull=True).location.code == "C2"


def test_dispatch_uses_warehouse_local_date_and_ignores_zero_expired_lines(
    staged_pallet, technician, monkeypatch
):
    code = staged_pallet.code
    assert not run(technician, LoadOperation(code, 2, "B1")).rejected
    assert not run(technician, UnloadOperation(code, 3, "B1", SHIPMENT)).rejected
    line = staged_pallet.lines.select_related("lot__product").get()
    zero_lot = Lot.objects.create(
        product=line.lot.product, lot_code="ZERO", expiry_date=date(2030, 1, 1)
    )
    staged_pallet.lines.create(lot=zero_lot, units=0)
    assert (
        run(technician, DispatchOperation(code, 4, "WRONG")).payload["error"]["code"]
        == "shipment_reference_mismatch"
    )
    monkeypatch.setattr(
        "warehouse.placement.timezone.now", lambda: datetime(2031, 1, 1, 19, tzinfo=UTC)
    )
    key = uuid4()
    command = DispatchOperation(code, 4, SHIPMENT)
    expired = run(technician, command, key)
    assert expired.payload["error"]["code"] == "expired_shipment_lot"
    assert not RevisedMovement.objects.filter(action="dispatch").exists()
    monkeypatch.setattr(
        "warehouse.placement.timezone.now", lambda: datetime(2031, 1, 1, 12, tzinfo=UTC)
    )
    assert run(technician, command, key) == expired
    assert not run(technician, command).rejected
    assert StockLedgerEntry.objects.get(movement__action="dispatch").units_delta == -7


def test_placement_requires_current_role_and_revised_mode(
    staged_pallet, auditor, technician, client_for
):
    assert (
        confirm(client_for(auditor), "load", staged_pallet, 2, destination="B1").status_code == 403
    )
    assert client_for(technician).post("/api/v1/pallets/", {}, format="json").status_code == 404
    assert not Occupancy.objects.exists()


def test_transfer_rollback_restores_source_if_movement_insert_fails(
    staged_pallet, technician, monkeypatch
):
    assert not run(technician, LoadOperation(staged_pallet.code, 2, "B1")).rejected
    original = RevisedMovement.save

    def fail_transfer(self, *args, **kwargs):
        if self.action == "transfer":
            raise IntegrityError("synthetic failed movement")
        return original(self, *args, **kwargs)

    command = TransferOperation(staged_pallet.code, 3, "C1", "B1")
    key = uuid4()
    with monkeypatch.context() as patch:
        patch.setattr(RevisedMovement, "save", fail_transfer)
        with pytest.raises(IntegrityError, match="synthetic failed movement"):
            run(technician, command, key)
    assert Occupancy.objects.get(pallet=staged_pallet, ended_at__isnull=True).location.code == "B1"
    staged_pallet.refresh_from_db()
    assert staged_pallet.revision == 3
    assert not run(technician, command, key).rejected
    assert Occupancy.objects.get(pallet=staged_pallet, ended_at__isnull=True).location.code == "C1"


def test_database_rejects_movement_with_wrong_endpoints(staged_pallet, technician):
    assert not run(technician, LoadOperation(staged_pallet.code, 2, "B1")).rejected
    load = RevisedMovement.objects.get(action="load")
    with pytest.raises(IntegrityError), transaction.atomic():
        RevisedMovement.objects.filter(pk=load.pk).update(destination=None)

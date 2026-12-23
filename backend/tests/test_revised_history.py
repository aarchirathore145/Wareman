from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event

import pytest
from django.db import connection, connections
from django.test.utils import CaptureQueriesContext

from tests.test_placement import SHIPMENT, stage
from tests.test_receiving import receiving_product, revised_mode, run  # noqa: F401
from warehouse import stock_operations
from warehouse.models import Adjustment, AuditLog, RevisedMovement, StockCount
from warehouse.placement import DispatchOperation, LoadOperation, UnloadOperation
from warehouse.stock_control import (
    ApproveAdjustment,
    LotQuantity,
    OpenCount,
    RequestAdjustment,
    SubmitCount,
)

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)
ROOT = "/api/v1/history/"


def outbound(technician, admin):
    pallet = stage(technician, "HISTORY-PALLET")
    assert not run(admin, LoadOperation(pallet.code, 2, "B1")).rejected
    assert not run(admin, UnloadOperation(pallet.code, 3, "B1", SHIPMENT)).rejected
    return pallet


def timeline(client, pallet):
    return client.get(f"{ROOT}pallet/", {"code": pallet.code}).json()["results"]


def test_timeline_scopes_filters_and_movement_detail(
    product, technician, admin, auditor, client_for
):
    pallet = outbound(technician, admin)
    tech = client_for(technician)
    reviewer = client_for(auditor)
    assert [event["action"] for event in timeline(tech, pallet)] == ["receive", "load", "unload"]
    assert not run(admin, DispatchOperation(pallet.code, 4, SHIPMENT)).rejected
    with CaptureQueriesContext(connection) as queries:
        assert [event["action"] for event in timeline(tech, pallet)] == ["receive"]
    movement_sql = [
        query["sql"] for query in queries if '"warehouse_revisedmovement"' in query["sql"]
    ]
    assert len(movement_sql) == 1
    assert '"warehouse_revised_pallet"."state"' in movement_sql[0]
    assert len(timeline(reviewer, pallet)) == len(timeline(client_for(admin), pallet)) == 4
    assert tech.get(f"{ROOT}movements/").status_code == 403
    listed = reviewer.get(
        f"{ROOT}movements/",
        {
            "location": "a1",
            "actor": admin.pk,
            "action": "dispatch",
            "code": pallet.code,
        },
    ).json()["results"]
    assert len(listed) == 1
    uri = f"{ROOT}movements/{listed[0]['id']}/"
    detail = reviewer.get(uri).json()
    assert (
        detail["actor"],
        detail["source"],
        detail["destination"],
        detail["shipment_reference"],
    ) == (
        admin.username,
        "A1",
        None,
        SHIPMENT,
    )
    assert tech.get(uri).status_code == 403
    assert reviewer.post(f"{ROOT}movements/", {}).status_code == 405

    own = stage(technician, "HISTORY-OWN")
    run(admin, LoadOperation(own.code, 2, "B1"))
    run(admin, UnloadOperation(own.code, 3, "B1", SHIPMENT))
    run(technician, DispatchOperation(own.code, 4, SHIPMENT))
    assert [event["action"] for event in timeline(tech, own)] == ["receive", "dispatch"]


def test_dispatch_timeline_visibility_uses_its_own_postgresql_snapshot(
    product,
    technician,
    admin,
    auditor,
    client_for,
    monkeypatch,
):
    if connection.vendor != "postgresql":
        pytest.skip("Requires independent PostgreSQL reader and writer snapshots.")
    pallet = outbound(technician, admin)
    tech = client_for(technician)
    reviewer = client_for(auditor)
    wrote_dispatch = Event()
    allow_commit = Event()
    succeed = stock_operations._succeed

    def pause_dispatch(request, effects):
        result = succeed(request, effects)
        if request.command_type == "dispatch":
            wrote_dispatch.set()
            assert allow_commit.wait(10)
        return result

    def dispatch():
        try:
            return run(admin, DispatchOperation(pallet.code, 4, SHIPMENT))
        finally:
            connections.close_all()

    monkeypatch.setattr(stock_operations, "_succeed", pause_dispatch)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(dispatch)
        try:
            assert wrote_dispatch.wait(5)
            stale_queue = tech.get("/api/v1/dock/queues/", {"queue": "outbound"}).json()
            assert any(row["code"] == pallet.code for row in stale_queue)
            assert [event["action"] for event in timeline(tech, pallet)] == [
                "receive",
                "load",
                "unload",
            ]
        finally:
            allow_commit.set()
        assert not future.result(timeout=5).rejected
    assert [event["action"] for event in timeline(tech, pallet)] == ["receive"]
    assert [event["action"] for event in timeline(reviewer, pallet)] == [
        "receive",
        "load",
        "unload",
        "dispatch",
    ]


def test_local_day_window_and_stable_ties(product, technician, admin, auditor, client_for):
    pallet = outbound(technician, admin)
    before = datetime(2031, 2, 1, 18, 29, 59, tzinfo=UTC)
    midnight = datetime(2031, 2, 1, 18, 30, tzinfo=UTC)
    RevisedMovement.objects.filter(pallet=pallet, action="receive").update(occurred_at=before)
    tied = RevisedMovement.objects.filter(pallet=pallet).exclude(action="receive")
    tied.update(occurred_at=midnight)
    expected = [str(pk) for pk in tied.order_by("-pk").values_list("pk", flat=True)]
    events = (
        client_for(auditor)
        .get(
            f"{ROOT}movements/",
            {
                "code": pallet.code,
                "start": "2031-02-02",
                "end": "2031-02-02",
            },
        )
        .json()["results"]
    )
    assert [event["id"] for event in events] == expected


def test_audit_filters_safe_rejection_trace_and_read_only_access(
    product,
    technician,
    admin,
    auditor,
    client_for,
):
    pallet = outbound(technician, admin)
    lot = pallet.lines.get().lot
    opened = run(technician, OpenCount(pallet.code, 4))
    count = StockCount.objects.get(pk=opened.payload["subject_id"])
    assert not run(
        technician, SubmitCount(pallet.code, count.pk, (LotQuantity(lot.pk, 6),))
    ).rejected
    requested = run(
        technician,
        RequestAdjustment(
            pallet.code,
            4,
            "Observed shortfall",
            (LotQuantity(lot.pk, -1),),
            count.pk,
        ),
    )
    adjustment = Adjustment.objects.get(pk=requested.payload["subject_id"])
    assert not run(admin, ApproveAdjustment(pallet.code, adjustment.pk)).rejected
    rejection = run(technician, DispatchOperation(pallet.code, 5, "INCORRECT"))
    reference = rejection.payload["error"]["reference"]

    api = client_for(auditor)
    rejected = api.get(
        f"{ROOT}audit/",
        {
            "outcome": "rejected",
            "reference": reference,
            "actor": technician.pk,
        },
    ).json()["results"]
    assert len(rejected) == 1
    assert rejected[0]["reason_code"] == "shipment_reference_mismatch"
    audit_uri = f"{ROOT}audit/{rejected[0]['id']}/"
    assert client_for(technician).get(audit_uri).status_code == 403
    assert api.patch(audit_uri, {}).status_code == 405
    count_uri = f"{ROOT}audit/counts/{count.pk}/"
    trace = api.get(count_uri).json()["results"]
    assert [event["action"] for event in trace] == [
        "open_stock_count",
        "submit_stock_count",
        "request_adjustment",
        "approve_adjustment",
    ]
    assert [event["actor"] for event in trace] == [technician.username] * 3 + [admin.username]
    assert trace[2]["after"]["reason"] == "Observed shortfall"
    assert trace[-1]["after"]["status"] == "approved"
    assert client_for(technician).get(count_uri).status_code == 403

    fixture = AuditLog.objects.create(
        actor=admin,
        action="account_role_changed",
        subject_type="account",
        subject_id=technician.pk,
        before={"role": "technician", "password": "synthetic-excluded-field"},
        after={"role": "auditor", "session": "synthetic-excluded-field"},
    )
    found = api.get(
        f"{ROOT}audit/",
        {
            "entity": "account",
            "subject": technician.pk,
            "action": "account_role_changed",
        },
    ).json()["results"]
    assert len(found) == 1 and found[0]["id"] == str(fixture.pk)
    assert found[0]["before"] == {"role": "technician"}
    assert found[0]["after"] == {"role": "auditor"}

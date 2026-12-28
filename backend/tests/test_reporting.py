import csv
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from django.db import close_old_connections, connection

from tests.test_placement import stage
from tests.test_receiving import (
    RECEIPT,
    add_line,
    receiving_product,  # noqa: F401
    register,
    revised_mode,  # noqa: F401
    run,
)
from warehouse import reporting_selectors
from warehouse.models import Location, RevisedMovement
from warehouse.placement import LoadOperation, TransferOperation
from warehouse.receiving import ReceiveOperation

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)
ROOT = "/api/v1/reports/"


def test_reports_share_capacity_and_count_distinct_positive_on_hand_pallets(
    technician, auditor, product, client_for
):
    api = client_for(auditor)
    register(technician, "REPORT-1")
    assert not add_line(technician, code="REPORT-1", lot="FIRST", units=2**53 + 1).rejected
    assert not add_line(technician, code="REPORT-1", lot="SECOND", units=2, revision=1).rejected
    assert not run(technician, ReceiveOperation("REPORT-1", 2, RECEIPT)).rejected
    assert not run(technician, LoadOperation("REPORT-1", 3, "B1")).rejected
    stage(technician, "REPORT-2", units=5)
    document = api.get(f"{ROOT}dashboard/").json()
    assert document["map"] == api.get("/api/v1/warehouse/map/").json()
    assert document["map"]["capacity"]["occupied"] == 1
    expected = {
        "units": str(2**53 + 8),
        "rack_units": str(2**53 + 3),
        "dock_units": "5",
        "pallet_count": 2,
    }
    assert document["inventory"]["total"] == expected
    product = document["inventory"]["products"][0]
    assert {field: product[field] for field in expected} == expected
    assert len(document["inventory"]["lots"]) == 3
    filtered = api.get(f"{ROOT}dashboard/", {"search": "SECOND"}).json()
    assert filtered["inventory"]["total"]["units"] == "2"


def test_all_blocked_and_current_report_permissions(
    technician, client_for, admin, auditor, revised
):
    Location.objects.exclude(code="A1").update(is_blocked=True, maintenance_reason="Inspection")
    for actor in (admin, auditor):
        capacity = client_for(actor).get(f"{ROOT}dashboard/").json()["map"]["capacity"]
        assert capacity == {
            "racks": 24,
            "occupied": 0,
            "free": 0,
            "blocked": 24,
            "usable": 0,
            "utilization": None,
        }
    for route in ("dashboard/", "inventory.csv", "movements.csv"):
        assert client_for(technician).get(f"{ROOT}{route}").status_code == 403


def test_reports_and_exports_use_local_dates_and_optional_location(
    technician, admin, product, client_for
):
    pallet = stage(technician, "REPORT-TREND")
    assert not run(technician, LoadOperation(pallet.code, 2, "B1")).rejected
    rejected = run(technician, TransferOperation(pallet.code, 3, "B1", "B1"))
    assert rejected.rejected
    assert run(technician, TransferOperation(pallet.code, 3, "B1", "B1")).rejected
    RevisedMovement.objects.update(occurred_at=datetime(2026, 12, 25, 18, 30, tzinfo=UTC))
    api = client_for(admin)
    first = api.get(f"{ROOT}dashboard/").json()
    assert first["rejections"] == [{"reason_code": rejected.payload["error"]["code"], "count": 2}]
    assert [row["action"] for row in first["recent"]] == ["load", "receive"]
    RevisedMovement.objects.filter(action="receive").update(
        occurred_at=datetime(2026, 12, 25, 18, 29, tzinfo=UTC)
    )
    RevisedMovement.objects.filter(action="load").update(
        occurred_at=datetime(2026, 12, 25, 18, 30, tzinfo=UTC)
    )
    filters = {"start": "2026-12-26", "end": "2026-12-26", "location": "b1"}
    report = api.get(f"{ROOT}dashboard/", filters).json()
    assert report["trends"] == [{"day": "2026-12-26", "action": "load", "count": 1}]
    assert not api.get(f"{ROOT}dashboard/", {**filters, "location": "C1"}).json()["trends"]
    across_midnight = api.get(
        f"{ROOT}dashboard/", {"start": "2026-12-25", "end": "2026-12-26"}
    ).json()
    assert across_midnight["trends"] == [
        {"day": "2026-12-25", "action": "receive", "count": 1},
        {"day": "2026-12-26", "action": "load", "count": 1},
    ]
    assert api.get(f"{ROOT}dashboard/", {"start": "2026-12-26"}).status_code == 400

    movements = api.get(f"{ROOT}movements.csv", filters, HTTP_ACCEPT="text/csv")
    assert movements["Content-Type"].startswith("text/csv")
    assert 'filename="wareman-movements.csv"' in movements["Content-Disposition"]
    rows = list(csv.reader(io.StringIO(movements.content.decode())))
    assert ["location", "B1"] in rows
    assert ["start", "2026-12-26"] in rows
    assert len(rows[-1]) == len(rows[-2]) and rows[-1][1:3] == [pallet.code, "load"]

    inventory = api.get(f"{ROOT}inventory.csv", {"search": "REPORT-TREND"}, HTTP_ACCEPT="text/csv")
    rows = list(csv.reader(io.StringIO(inventory.content.decode())))
    assert rows[0][0] == "generated_at" and rows[1][0] == "snapshot_at"
    assert rows[-1][0] == pallet.code and rows[-1][-2:] == ["rack", "7"]
    invalid = api.get(f"{ROOT}movements.csv", {"start": "invalid"}, HTTP_ACCEPT="text/csv")
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "validation_error"
    formula = api.get(f"{ROOT}inventory.csv", {"search": "=1+1"})
    assert ["search", "'=1+1"] in list(csv.reader(io.StringIO(formula.content.decode())))


def test_concurrent_load_cannot_split_map_and_inventory_snapshots(
    technician, auditor, product, client_for, monkeypatch
):
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL MVCC and an independent connection")
    stage(technician, "REPORT-RACE")
    original_map = reporting_selectors.warehouse_snapshot

    def load_concurrently():
        try:
            assert not run(technician, LoadOperation("REPORT-RACE", 2, "B1")).rejected
        finally:
            close_old_connections()

    def map_then_load(actor):
        grid = original_map(actor)
        with ThreadPoolExecutor(max_workers=1) as thread:
            thread.submit(load_concurrently).result(timeout=10)
        return grid

    api = client_for(auditor)
    with monkeypatch.context() as patch:
        patch.setattr(reporting_selectors, "warehouse_snapshot", map_then_load)
        snapshot = api.get(f"{ROOT}dashboard/").json()
    assert snapshot["map"]["capacity"]["occupied"] == 0
    assert snapshot["inventory"]["total"]["dock_units"] == "7"
    assert all(row["action"] != "load" for row in snapshot["recent"])
    current = api.get(f"{ROOT}dashboard/").json()
    assert current["map"]["capacity"]["occupied"] == 1
    assert current["inventory"]["total"]["rack_units"] == "7"
    assert any(row["action"] == "load" for row in current["recent"])

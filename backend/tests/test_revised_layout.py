from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.roles import Role
from warehouse import layout_services, revised_selectors, services
from warehouse.mode import LegacyInventoryPresent, WarehouseModeUnavailable, enable_revised_layout
from warehouse.models import (
    AuditLog,
    Location,
    Movement,
    Occupancy,
    Pallet,
    Receipt,
    RevisedPallet,
    RevisedPalletState,
    Zone,
)
from warehouse.sample_data import delete_sample_history, ensure_sample_history

MAP = "/api/v1/warehouse/map/"
LAYOUT = "/api/v1/warehouse/"


@pytest.fixture
def revised():
    enable_revised_layout()


def _pallet(code, state=RevisedPalletState.STAGED_IN, category="DEMO_GENERAL"):
    return RevisedPallet.objects.create(
        code=code,
        state=state,
        category_code=category,
        receipt=Receipt.objects.create(reference=f"RECEIPT-{code}"),
    )


def _occupy(code, *, ended=False):
    moment = timezone.now()
    return Occupancy.objects.create(
        pallet=_pallet(f"PALLET-{code}", state=RevisedPalletState.STORED),
        location=Location.objects.get(code=code),
        started_at=moment,
        ended_at=moment if ended else None,
    )


def _block(client, code="B1", reason="Inspect beam"):
    return client.post(f"{LAYOUT}location/{code}/block/", {"reason": reason})


def _zone(client, **payload):
    return client.patch(f"{LAYOUT}zones/DEMO_NORTH/", payload, format="json")


def test_map_uses_active_occupancy_and_capacity_from_one_query(revised, admin, client_for):
    _occupy("B1")
    _occupy("C1", ended=True)
    _pallet("STAGED")
    api = client_for(admin)
    assert _block(api, "D1").status_code == 204
    with CaptureQueriesContext(connection) as queries:
        snapshot = revised_selectors.warehouse_snapshot(admin)
    # Mode and actor are checked separately. Inventory is read in one SELECT.
    assert len(queries) == 3
    assert snapshot.capacity.occupied == 1
    response = api.get(MAP)
    assert response.status_code == 200
    data = response.json()
    assert len(data["cells"]) == len({cell["code"] for cell in data["cells"]}) == 25
    cells = {cell["code"]: cell for cell in data["cells"]}
    assert [cell["code"] for cell in data["cells"] if cell["status"] == "DOCK"] == ["A1"]
    assert cells["B1"]["pallet"]["code"] == "PALLET-B1"
    assert cells["C1"]["status"] == "FREE" and cells["C1"]["pallet"] is None
    assert cells["D1"]["status"] == "BLOCKED"
    assert data["capacity"] == {
        "racks": 24,
        "occupied": 1,
        "free": 22,
        "blocked": 1,
        "usable": 23,
        "utilization": 100 / 23,
    }
    for state in ("occupied", "free", "blocked"):
        assert data["capacity"][state] == sum(
            cell["status"] == state.upper() for cell in cells.values()
        )


def test_all_blocked_capacity_is_unavailable(revised, auditor, client_for):
    Location.objects.filter(kind="storage").update(is_blocked=True, maintenance_reason="Inspection")
    data = client_for(auditor).get(MAP).json()
    assert data["capacity"] == {
        "racks": 24,
        "occupied": 0,
        "free": 0,
        "blocked": 24,
        "usable": 0,
        "utilization": None,
    }


@pytest.mark.parametrize("role", Role.values)
def test_location_read_for_each_role(revised, role, make_user, client_for):
    _occupy("B1")
    _occupy("B2", ended=True)
    Location.objects.filter(code="B2").update(is_blocked=True, maintenance_reason="Inspection")
    client = client_for(make_user(role))
    detail = client.get(f"{LAYOUT}location/b1/").json()
    assert detail["zone"] == {
        "code": "DEMO_NORTH",
        "allowed_categories": ["DEMO_GENERAL"],
        "occupied_slot_cap": 9,
        "occupied": 1,
        "racks": 9,
    }
    assert detail["pallet"] == {
        "code": "PALLET-B1",
        "category_code": "DEMO_GENERAL",
        "description": "",
        "revision": "0",
    }
    blocked = client.get(f"{LAYOUT}location/B2/").json()
    assert blocked["pallet"] is None and blocked["maintenance_reason"] == "Inspection"
    assert client.get(f"{LAYOUT}location/H8/").status_code == 404


def test_selected_pallet_uses_capacity_category_and_availability(revised, technician, client_for):
    _pallet("SELECTED")
    _pallet("DRAFT", RevisedPalletState.DRAFT)
    _occupy("B1")
    _occupy("A3")
    _occupy("C1", ended=True)
    Location.objects.filter(code="D1").update(is_blocked=True, maintenance_reason="Damaged rack")
    south = Zone.objects.get(code="DEMO_SOUTH")
    south.occupied_slot_cap = 1
    south.save(update_fields=["occupied_slot_cap"])
    api = client_for(technician)
    assert api.get(f"{LAYOUT}placement-pallets/").json() == [
        {"code": "SELECTED", "category_code": "DEMO_GENERAL", "revision": "0"}
    ]
    data = api.get(MAP, {"pallet": "SELECTED"}).json()
    assert set(data["eligible_racks"]) == {"C1", "E1", "A2", "B2", "C2", "D2", "E2"}
    assert data["capacity"]["free"] == 21
    south.allowed_categories = ["DEMO_OTHER"]
    south.occupied_slot_cap = 15
    south.save(update_fields=["allowed_categories", "occupied_slot_cap"])
    assert api.get(MAP, {"pallet": "SELECTED"}).json()["eligible_racks"] == data["eligible_racks"]
    Zone.objects.filter(code="DEMO_NORTH").update(occupied_slot_cap=1)
    assert api.get(MAP, {"pallet": "SELECTED"}).json()["eligible_racks"] == []
    assert api.get(MAP, {"pallet": "DRAFT"}).status_code == 404


def test_block_and_reopen_with_before_and_after_audit(revised, admin, client_for):
    api = client_for(admin)
    _occupy("B2")
    assert _block(api, "A1").status_code == 409
    assert _block(api, "B2").status_code == 409
    assert _block(api, reason="  ").status_code == 400
    assert _block(api, reason="  Inspect beam  ").status_code == 204
    assert api.get(MAP).json()["capacity"]["usable"] == 23
    assert _block(api).status_code == 409
    assert api.post(f"{LAYOUT}location/B1/reopen/").status_code == 204
    assert api.post(f"{LAYOUT}location/B1/reopen/").status_code == 409
    assert api.get(MAP).json()["capacity"]["usable"] == 24
    blocked, reopened = AuditLog.objects.order_by("pk")
    assert (blocked.actor, blocked.subject_type, blocked.subject_id) == (
        admin,
        "location",
        Location.objects.get(code="B1").pk,
    )
    assert blocked.before == {"is_blocked": False, "maintenance_reason": ""}
    assert blocked.after == {"is_blocked": True, "maintenance_reason": "Inspect beam"}
    assert (reopened.action, reopened.before, reopened.after) == (
        "rack_reopened",
        blocked.after,
        blocked.before,
    )


def test_zone_changes_preserve_placements_and_check_rack_count(revised, admin, client_for):
    _occupy("B1")
    api = client_for(admin)
    assert _zone(api, occupied_slot_cap=-1).status_code == 400
    assert _zone(api, occupied_slot_cap=10).status_code == 400
    assert _zone(api, occupied_slot_cap=0).status_code == 409
    assert _zone(api, allowed_categories=["DEMO_COLD"]).status_code == 409
    assert _zone(api, allowed_categories=["bad code"]).status_code == 400
    assert _zone(api, allowed_categories=["DEMO_GENERAL", "demo_general"]).status_code == 400
    zone = Zone.objects.get(code="DEMO_NORTH")
    assert zone.occupied_slot_cap == 9 and zone.allowed_categories == ["DEMO_GENERAL"]
    assert (
        _zone(
            api, occupied_slot_cap=1, allowed_categories=[" demo_general ", "DEMO_COLD"]
        ).status_code
        == 204
    )
    event = AuditLog.objects.get(action="zone_configured")
    assert event.actor_id == admin.pk and event.subject_id == zone.pk
    assert event.before == {"occupied_slot_cap": 9, "allowed_categories": ["DEMO_GENERAL"]}
    assert event.after == {
        "occupied_slot_cap": 1,
        "allowed_categories": ["DEMO_COLD", "DEMO_GENERAL"],
    }
    assert _zone(api, occupied_slot_cap=1).status_code == 204
    assert AuditLog.objects.count() == 1


@pytest.mark.parametrize("role", [Role.TECHNICIAN, Role.AUDITOR])
def test_layout_writes_forbidden_at_http_and_service_boundaries(
    revised, role, make_user, client_for
):
    user = make_user(role)
    api = client_for(user)
    assert _block(api).status_code == 403
    assert api.post(f"{LAYOUT}location/B1/reopen/").status_code == 403
    assert _zone(api, occupied_slot_cap=0).status_code == 403
    for write in (
        lambda: layout_services.block_rack(user, code="B1", reason="Audit"),
        lambda: layout_services.reopen_rack(user, code="B1"),
        lambda: layout_services.update_zone(user, code="DEMO_NORTH", occupied_slot_cap=0),
    ):
        with pytest.raises(layout_services.LayoutWriteDenied):
            write()
    assert api.get(MAP, {"pallet": "SELECTED"}).status_code == (
        403 if role == Role.AUDITOR else 404
    )
    assert api.get(f"{LAYOUT}placement-pallets/").status_code == (
        403 if role == Role.AUDITOR else 200
    )
    if role == Role.AUDITOR:
        with pytest.raises(revised_selectors.LayoutReadDenied):
            revised_selectors.warehouse_snapshot(user, selected_code="SELECTED")
        with pytest.raises(revised_selectors.LayoutReadDenied):
            revised_selectors.placement_pallets(user)
    type(user).objects.filter(pk=user.pk).update(is_active=False)
    with pytest.raises(revised_selectors.LayoutReadDenied):
        revised_selectors.warehouse_snapshot(user)
    assert not AuditLog.objects.exists()


@pytest.mark.parametrize("action", ["block", "reopen", "zone"])
def test_failed_audit_rolls_back_configuration(revised, admin, monkeypatch, action):
    rack = Location.objects.get(code="B1")
    if action == "reopen":
        Location.objects.filter(pk=rack.pk).update(is_blocked=True, maintenance_reason="Inspection")
        rack.refresh_from_db()

    def reject_audit(**kwargs):
        raise IntegrityError("forced layout audit failure")

    monkeypatch.setattr(AuditLog.objects, "create", reject_audit)
    with pytest.raises(IntegrityError, match="forced layout audit failure"):
        if action == "block":
            layout_services.block_rack(admin, code="B1", reason="Inspection")
        elif action == "reopen":
            layout_services.reopen_rack(admin, code="B1")
        else:
            layout_services.update_zone(admin, code="DEMO_NORTH", occupied_slot_cap=0)
    actual = Location.objects.get(pk=rack.pk)
    assert (actual.is_blocked, actual.maintenance_reason) == (
        rack.is_blocked,
        rack.maintenance_reason,
    )
    assert Zone.objects.get(code="DEMO_NORTH").occupied_slot_cap == 9
    assert not AuditLog.objects.exists()


def test_legacy_database_cannot_expose_revised_controls(admin, client_for, load_payload):
    api = client_for(admin)
    assert api.get(f"{LAYOUT}mode/").json()["mode"] == "legacy"
    assert _block(api).status_code == 404
    assert api.get(MAP).status_code == 404
    assert api.post("/api/v1/pallets/", load_payload()).status_code == 201
    with pytest.raises(LegacyInventoryPresent):
        enable_revised_layout()
    assert not RevisedPallet.objects.exists()


def test_revised_database_fences_legacy_api_and_alternate_writers(
    revised, admin, admin_client, client_for, load_payload
):
    api = client_for(admin)
    assert api.get(f"{LAYOUT}mode/").json()["mode"] == "revised"
    for route in ("locations/", "pallets/", "movements/", "shuttles/", "dashboard/summary/"):
        assert api.get(f"/api/v1/{route}").status_code == 404
    assert api.post("/api/v1/pallets/", load_payload()).status_code == 404
    assert api.post("/api/v1/pallets/1/unload/").status_code == 404
    for write in (
        lambda: services.load_pallet(SimpleNamespace(), actor=admin),
        lambda: services.unload_pallet(1, actor=admin),
        lambda: ensure_sample_history(actor=admin),
        delete_sample_history,
    ):
        with pytest.raises(WarehouseModeUnavailable):
            write()
    with pytest.raises(CommandError, match="skip-history"):
        call_command("seed_demo")
    with pytest.raises(CommandError, match="current layout mode"):
        call_command("reset_sample_data", confirm_database=str(connection.settings_dict["NAME"]))
    rack = Location.objects.get(code="B1")
    assert (
        admin_client.post(
            reverse("admin:warehouse_location_change", args=[rack.pk]),
            {"is_blocked": True, "maintenance_reason": "Unauthorized Admin write"},
        ).status_code
        == 403
    )
    assert not Pallet.objects.exists() and not Movement.objects.exists()
    assert not Occupancy.objects.exists() and not AuditLog.objects.exists()


@pytest.mark.parametrize(
    "policy,error",
    [
        ({"occupied_slot_cap": 1.5}, layout_services.InvalidZoneCap),
        ({"occupied_slot_cap": True}, layout_services.InvalidZoneCap),
        ({"allowed_categories": "A"}, layout_services.InvalidCategories),
        ({"allowed_categories": [1]}, layout_services.InvalidCategories),
    ],
)
def test_direct_zone_calls_reject_invalid_types(revised, admin, policy, error):
    with pytest.raises(error):
        layout_services.update_zone(admin, code="DEMO_NORTH", **policy)
    zone = Zone.objects.get(code="DEMO_NORTH")
    assert zone.occupied_slot_cap == 9
    assert zone.allowed_categories == ["DEMO_GENERAL"]
    assert not AuditLog.objects.exists()

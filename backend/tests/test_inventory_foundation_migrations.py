from datetime import timedelta

import pytest
from django.contrib.auth.hashers import make_password
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.utils import timezone

from accounts.models import User
from warehouse.models import Location, Movement, Occupancy, Pallet, PalletLine, RevisedPallet, Zone

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

LEGACY = "0002_seed_grid_and_shuttle"
FOUNDATION = "0003_revised_inventory_foundation"
LAYOUT = "0004_seed_demo_warehouse_layout"
FINAL = "0005_enforce_revised_location_constraints"


def _migrate_warehouse(name):
    executor = MigrationExecutor(connection)
    target = [("warehouse", name)]
    executor.migrate(target)
    if name is not None:
        return executor.loader.project_state(
            target + executor.loader.graph.leaf_nodes("accounts")
        ).apps


@pytest.fixture
def migrate_warehouse():
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes("warehouse")
    yield _migrate_warehouse
    MigrationExecutor(connection).migrate(latest)


def _legacy_snapshot(apps):
    snapshot = {}
    for app, model in (
        ("accounts", "User"),
        ("warehouse", "Pallet"),
        ("warehouse", "Movement"),
        ("warehouse", "Shuttle"),
    ):
        snapshot[model] = list(apps.get_model(app, model).objects.order_by("pk").values())
    snapshot["Location"] = list(
        apps.get_model("warehouse", "Location")
        .objects.order_by("pk")
        .values("pk", "code", "row", "column", "kind")
    )
    return snapshot


def test_fresh_migrations_build_the_grid_without_stock(migrate_warehouse):
    migrate_warehouse(None)
    assert Location._meta.db_table not in connection.introspection.table_names()
    migrate_warehouse(FINAL)
    assert Location.objects.count() == 25
    assert Location.objects.get(kind="transfer").code == "A1"
    assert Zone.objects.get(code="DEMO_NORTH").locations.count() == 9
    assert Zone.objects.get(code="DEMO_SOUTH").locations.count() == 15
    for model in (Pallet, Movement, RevisedPallet, PalletLine, Occupancy):
        assert not model.objects.exists()


def test_upgrade_and_rollback_preserve_legacy_records_and_api(migrate_warehouse, client_for):
    apps = migrate_warehouse(LEGACY)
    legacy_pallets = apps.get_model("warehouse", "Pallet").objects
    legacy_movements = apps.get_model("warehouse", "Movement").objects
    legacy_locations = apps.get_model("warehouse", "Location").objects
    user = apps.get_model("accounts", "User").objects.create(
        username="legacy_operator",
        email="legacy_operator@example.test",
        role="technician",
        password=make_password("Fixture-Only-42"),
    )
    shuttle = apps.get_model("warehouse", "Shuttle").objects.get(identifier="SH-01")
    loaded_at = timezone.now() - timedelta(days=1)
    unloaded_at = loaded_at + timedelta(hours=1)
    old_pallet = legacy_pallets.create(
        pallet_number="REUSED-001",
        barcode="REUSED-BARCODE",
        product_name="Free text without a lot or receipt",
        location=legacy_locations.get(code="B2"),
        quantity=15,
        status="unloaded",
        loaded_at=loaded_at,
        unloaded_at=unloaded_at,
    )
    stored_pallet = legacy_pallets.create(
        pallet_number=old_pallet.pallet_number,
        barcode=old_pallet.barcode,
        product_name="Another legacy load",
        location=legacy_locations.get(code="C2"),
        quantity=27,
        status="stored",
        loaded_at=unloaded_at,
    )
    legacy_movements.create(
        pallet=old_pallet,
        location=old_pallet.location,
        kind="unload",
        shuttle=shuttle,
        actor=None,
        occurred_at=unloaded_at,
    )
    legacy_movements.create(
        pallet=stored_pallet,
        location=stored_pallet.location,
        kind="load",
        shuttle=shuttle,
        actor=user,
        occurred_at=unloaded_at,
    )
    original = _legacy_snapshot(apps)

    new_apps = migrate_warehouse(FINAL)
    assert _legacy_snapshot(new_apps) == original
    for name in ("Product", "Lot", "Receipt", "RevisedPallet", "PalletLine", "Occupancy"):
        assert not new_apps.get_model("warehouse", name).objects.exists()

    rolled_back = migrate_warehouse(LEGACY)
    assert _legacy_snapshot(rolled_back) == original
    assert RevisedPallet._meta.db_table not in connection.introspection.table_names()
    assert _legacy_snapshot(migrate_warehouse(FINAL)) == original

    migrate_warehouse("0007_warehouse_layout_mode")
    api = client_for(User.objects.get(pk=user.pk))
    grid = api.get("/api/v1/locations/")
    assert grid.status_code == 200
    assert len(grid.json()) == 25
    assert api.get("/api/v1/locations/C2/").json()["pallet"]["id"] == stored_pallet.pk
    loaded = api.post(
        "/api/v1/pallets/",
        {
            "pallet_number": "UPGRADE-SMOKE",
            "barcode": "UPGRADE-SMOKE-BC",
            "product_name": "Legacy API stock",
            "quantity": 3,
            "location": "D2",
        },
    )
    assert loaded.status_code == 201
    loaded_id = loaded.json()["id"]
    unloaded = api.post(f"/api/v1/pallets/{loaded_id}/unload/")
    assert unloaded.status_code == 200
    assert Pallet.objects.get(pk=loaded_id).status == "unloaded"
    assert Movement.objects.filter(pallet_id=loaded_id).count() == 2
    assert _legacy_snapshot(new_apps)["Location"] == original["Location"]
    assert not RevisedPallet.objects.exists()
    assert not PalletLine.objects.exists()
    assert not Occupancy.objects.exists()


def test_demo_seed_refuses_a_grid_with_the_wrong_dock(migrate_warehouse):
    apps = migrate_warehouse(FOUNDATION)
    locations = apps.get_model("warehouse", "Location").objects
    locations.filter(code="A1").update(kind="storage")
    try:
        with pytest.raises(RuntimeError, match="A1 as its only dock"):
            migrate_warehouse(LAYOUT)
        assert not apps.get_model("warehouse", "Warehouse").objects.exists()
        assert not locations.exclude(warehouse=None).exists()
    finally:
        locations.filter(code="A1").update(kind="transfer")


def test_final_constraints_refuse_a_zone_cap_above_its_rack_count(migrate_warehouse):
    apps = migrate_warehouse(LAYOUT)
    zones = apps.get_model("warehouse", "Zone").objects
    zones.filter(code="DEMO_NORTH").update(occupied_slot_cap=10)
    try:
        with pytest.raises(RuntimeError, match="demo zone cap"):
            migrate_warehouse(FINAL)
    finally:
        zones.filter(code="DEMO_NORTH").update(occupied_slot_cap=9)


@pytest.mark.parametrize(
    ("starting_migration", "model_name", "fields"),
    [
        (
            FOUNDATION,
            "Product",
            {"sku": "ROLLBACK-SKU", "display_name": "Fixture", "category_code": "DEMO_GENERAL"},
        ),
        (LAYOUT, "Receipt", {"reference": "ROLLBACK-RECEIPT"}),
        (
            FINAL,
            "Product",
            {"sku": "ROLLBACK-SKU", "display_name": "Fixture", "category_code": "DEMO_GENERAL"},
        ),
        (FINAL, "Receipt", {"reference": "ROLLBACK-RECEIPT"}),
    ],
)
def test_populated_foundation_refuses_rollback_before_any_schema_change(
    migrate_warehouse, starting_migration, model_name, fields
):
    apps = migrate_warehouse(starting_migration)
    records = apps.get_model("warehouse", model_name).objects
    record = records.create(**fields)
    pallets = apps.get_model("warehouse", "RevisedPallet").objects
    if model_name == "Receipt" and starting_migration == FINAL:
        pallets.create(code="ROLLBACK-PALLET", receipt=record)

    recorder = MigrationRecorder(connection)
    applied = set(recorder.applied_migrations())
    try:
        with pytest.raises(RuntimeError, match="revised product or receipt records"):
            migrate_warehouse(LEGACY)
        assert set(recorder.applied_migrations()) == applied
        assert records.filter(pk=record.pk).exists()
        if model_name == "Receipt" and starting_migration == FINAL:
            assert pallets.filter(receipt_id=record.pk, code="ROLLBACK-PALLET").exists()
    finally:
        migrate_warehouse(starting_migration)
        if model_name == "Receipt":
            pallets.filter(receipt_id=record.pk).delete()
        records.filter(pk=record.pk).delete()

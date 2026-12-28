from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.urls import reverse
from django.utils import timezone

from warehouse.models import (
    Location,
    Lot,
    Occupancy,
    Pallet,
    PalletLine,
    Product,
    Receipt,
    RevisedPallet,
    RevisedPalletState,
    Warehouse,
    Zone,
)


@pytest.fixture
def product():
    return Product.objects.create(sku="SKU-001", display_name="Boxes", category_code="DEMO_GENERAL")


@pytest.fixture
def lot(product):
    return Lot.objects.create(product=product, lot_code="LOT-01")


@pytest.fixture
def pallet():
    receipt = Receipt.objects.create(reference="IN-001")
    return RevisedPallet.objects.create(
        code="PALLET-001",
        receipt=receipt,
        state=RevisedPalletState.STORED,
        category_code="DEMO_GENERAL",
    )


@pytest.fixture
def rack():
    return Location.objects.get(code="B2")


@pytest.fixture
def placement(pallet, rack):
    return Occupancy.objects.create(pallet=pallet, location=rack, started_at=timezone.now())


def test_fresh_layout_keeps_grid_and_demo_zones():
    warehouse = Warehouse.objects.get()
    assert (warehouse.code, warehouse.rows, warehouse.columns, warehouse.timezone) == (
        "DEMO",
        5,
        5,
        "Asia/Kolkata",
    )
    assert Location.objects.count() == warehouse.locations.count() == 25
    dock = warehouse.locations.get(kind="transfer")
    assert dock.code == "A1" and dock.zone_id is None and not dock.is_blocked
    assert Zone.objects.count() == 2
    for code, rows, rack_count in (("DEMO_NORTH", {1, 2}, 9), ("DEMO_SOUTH", {3, 4, 5}, 15)):
        zone = warehouse.zones.get(code=code)
        racks = zone.locations.all()
        assert zone.occupied_slot_cap == racks.count() == rack_count
        assert zone.allowed_categories == ["DEMO_GENERAL"]
        assert set(racks.values_list("row", flat=True)) == rows
        assert not racks.exclude(kind="storage", is_blocked=False, maintenance_reason="").exists()


def test_layout_seed_creates_no_inventory_or_paperwork():
    for model in (Product, Lot, Receipt, RevisedPallet, PalletLine, Occupancy):
        assert not model.objects.exists()


def test_timezone_validation_is_model_level():
    with pytest.raises(ValidationError, match="valid IANA"):
        Warehouse(code="OTHER", timezone="Not/A_Time_Zone").full_clean()


@pytest.mark.parametrize(
    ("model", "fields"),
    [
        (Warehouse, {"code": "DEMO"}),
        (Warehouse, {"code": "WRONG-GRID", "rows": 6}),
        (Warehouse, {"code": " \t"}),
        (Receipt, {"reference": "\t "}),
        (Product, {"sku": "\t ", "display_name": "Boxes", "category_code": "DEMO_GENERAL"}),
    ],
)
def test_warehouse_and_identifier_constraints(model, fields):
    with pytest.raises(IntegrityError), transaction.atomic():
        model.objects.create(**fields)


@pytest.mark.parametrize(("code", "cap"), [("DEMO_NORTH", 2), ("NEGATIVE", -1)])
def test_zone_code_and_cap_constraints(code, cap):
    with pytest.raises(IntegrityError), transaction.atomic():
        Zone.objects.create(warehouse=Warehouse.objects.get(), code=code, occupied_slot_cap=cap)


def test_sku_is_unique(product):
    with pytest.raises(IntegrityError), transaction.atomic():
        Product.objects.create(
            sku=product.sku, display_name="Other name", category_code=product.category_code
        )


def test_lot_identity_is_scoped_to_product(lot):
    other_product = Product.objects.create(
        sku="SKU-002", display_name="Other boxes", category_code="DEMO_GENERAL"
    )
    other_lot = Lot.objects.create(product=other_product, lot_code=lot.lot_code)
    assert other_lot.pk != lot.pk

    with pytest.raises(IntegrityError), transaction.atomic():
        Lot.objects.create(product=lot.product, lot_code=lot.lot_code)


def test_receipt_groups_pallets_with_a_unique_reference(pallet):
    other_pallet = RevisedPallet.objects.create(code="PALLET-002", receipt=pallet.receipt)
    assert set(pallet.receipt.pallets.all()) == {pallet, other_pallet}
    assert other_pallet.state == RevisedPalletState.DRAFT
    assert other_pallet.category_code is None

    with pytest.raises(IntegrityError), transaction.atomic():
        Receipt.objects.create(reference=pallet.receipt.reference)


def test_void_pallet_keeps_its_code_reserved(pallet):
    draft = RevisedPallet.objects.create(code="VOID-CODE", receipt=pallet.receipt)
    RevisedPallet.objects.filter(pk=draft.pk).update(state=RevisedPalletState.VOID)
    with pytest.raises(IntegrityError), transaction.atomic():
        RevisedPallet.objects.create(code=draft.code, receipt=pallet.receipt)


@pytest.mark.parametrize(
    "fields",
    [
        {"code": "\t "},
        {"revision": -1},
        {"state": "DISPATCHED"},
        {"state": RevisedPalletState.STAGED_IN, "category_code": None},
        {"state": RevisedPalletState.STORED, "category_code": " \t"},
    ],
)
def test_revised_pallet_checks_apply_to_database_writes(pallet, fields):
    with pytest.raises(IntegrityError), transaction.atomic():
        RevisedPallet.objects.filter(pk=pallet.pk).update(**fields)


def test_revised_pallet_requires_an_inbound_reference():
    with pytest.raises(IntegrityError), transaction.atomic():
        RevisedPallet.objects.create(code="NO-RECEIPT")


def test_pallet_lot_balance_is_unique_and_can_be_zero(pallet, lot):
    balance = PalletLine.objects.create(pallet=pallet, lot=lot, units=0)
    assert pallet.lines.get(lot=lot) == balance
    with pytest.raises(IntegrityError), transaction.atomic():
        PalletLine.objects.create(pallet=pallet, lot=lot, units=5)


def test_balance_rejects_negative_units(pallet, lot):
    with pytest.raises(IntegrityError), transaction.atomic():
        PalletLine.objects.create(pallet=pallet, lot=lot, units=-1)


def test_one_active_rack_per_pallet(placement):
    with pytest.raises(IntegrityError), transaction.atomic():
        Occupancy.objects.create(
            pallet=placement.pallet,
            location=Location.objects.get(code="C2"),
            started_at=timezone.now(),
        )


def test_one_active_pallet_per_rack(placement):
    other = RevisedPallet.objects.create(
        code="PALLET-002",
        receipt=placement.pallet.receipt,
        state=RevisedPalletState.STORED,
        category_code=placement.pallet.category_code,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        Occupancy.objects.create(
            pallet=other, location=placement.location, started_at=timezone.now()
        )


def test_closed_occupancies_do_not_reserve_rack_or_pallet(placement):
    finished = placement.started_at + timedelta(minutes=1)
    placement.ended_at = finished
    placement.save(update_fields=["ended_at"])
    next_placement = Occupancy.objects.create(
        pallet=placement.pallet, location=placement.location, started_at=finished
    )
    assert placement.pallet.occupancies.count() == 2
    assert placement.location.occupancies.get(ended_at__isnull=True) == next_placement


def test_occupancy_end_cannot_precede_start(placement):
    with pytest.raises(IntegrityError), transaction.atomic():
        Occupancy.objects.filter(pk=placement.pk).update(
            ended_at=placement.started_at - timedelta(seconds=1)
        )


def test_historical_relationships_protect_referenced_records(placement, lot):
    pallet = placement.pallet
    PalletLine.objects.create(pallet=pallet, lot=lot, units=7)
    for referenced in (lot.product, lot, pallet, pallet.receipt, placement.location):
        with pytest.raises(ProtectedError):
            referenced.delete()


@pytest.mark.parametrize(
    "fields",
    [
        {"warehouse": None},
        {"zone": None},
        {"kind": "transfer", "zone": None},
        {"is_blocked": True, "maintenance_reason": " \t"},
        {"is_blocked": False, "maintenance_reason": "Inspection"},
    ],
)
def test_rack_checks_apply_to_database_writes(rack, fields):
    with pytest.raises(IntegrityError), transaction.atomic():
        Location.objects.filter(pk=rack.pk).update(**fields)


def test_empty_rack_can_be_marked_blocked_with_a_reason(rack):
    Location.objects.filter(pk=rack.pk).update(is_blocked=True, maintenance_reason="Inspection")
    rack.refresh_from_db()
    assert rack.is_blocked and rack.maintenance_reason == "Inspection"


def test_legacy_location_admin_exposes_no_revised_stock_controls(admin_client, rack):
    response = admin_client.get(reverse("admin:warehouse_location_change", args=[rack.pk]))
    assert response.status_code == 200
    admin_form = response.context["adminform"]
    assert not admin_form.form.fields
    assert tuple(admin_form.readonly_fields) == ("code", "column", "row", "kind")


def test_location_admin_cannot_change_the_seeded_grid(admin_client):
    dock = Location.objects.get(code="A1")
    for action, args in (("add", []), ("change", [dock.pk]), ("delete", [dock.pk])):
        response = admin_client.post(
            reverse(f"admin:warehouse_location_{action}", args=args),
            {"code": "Z9", "_save": "Save", "post": "yes"},
        )
        assert response.status_code == 403

    dock.refresh_from_db()
    assert (dock.code, dock.kind) == ("A1", "transfer")
    assert Location.objects.count() == 25


def test_legacy_pallet_admin_view_cannot_save_stock(admin_client, rack):
    pallet = Pallet.objects.create(
        pallet_number="LEGACY-ADMIN",
        barcode="LEGACY-ADMIN-BC",
        product_name="Boxes",
        quantity=4,
        location=rack,
    )
    url = reverse("admin:warehouse_pallet_change", args=[pallet.pk])
    page = admin_client.get(url)
    assert page.status_code == 200
    assert not page.context["adminform"].form.fields
    assert admin_client.post(url, {"quantity": 99, "_save": "Save"}).status_code == 403
    pallet.refresh_from_db()
    assert pallet.quantity == 4


@pytest.mark.parametrize(
    "fields", [{"is_blocked": True, "maintenance_reason": "Inspection"}, {"kind": "storage"}]
)
def test_dock_cannot_be_blocked_or_changed_into_an_unzoned_rack(fields):
    with pytest.raises(IntegrityError), transaction.atomic():
        Location.objects.filter(code="A1").update(**fields)

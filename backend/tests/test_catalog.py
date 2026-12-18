from datetime import date
from types import SimpleNamespace

import pytest
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts.roles import Role
from warehouse import catalog_selectors, catalog_services
from warehouse.catalog_rules import InvalidCatalogValue, InvalidReceiptLot, validate_receipt_lot
from warehouse.mode import enable_revised_layout
from warehouse.models import (
    AuditLog,
    Location,
    Lot,
    Occupancy,
    PalletLine,
    Product,
    Receipt,
    RevisedPallet,
    RevisedPalletState,
    Shipment,
)

ROOT = "/api/v1/catalog/"
PRODUCT = dict(
    sku="SKU-01", display_name="Component", category_code=" demo_general ", tracks_expiry=True
)


@pytest.fixture
def revised():
    enable_revised_layout()


@pytest.fixture
def stock(revised):
    receipt = Receipt.objects.create(reference="TEST-IN")
    shipment = Shipment.objects.create(reference="TEST-OUT")
    a = Product.objects.create(
        sku="COMP-A", display_name="A", category_code="DEMO_GENERAL", tracks_expiry=True
    )
    b = Product.objects.create(sku="COMP-B", display_name="B", category_code="DEMO_GENERAL")
    first = Lot.objects.create(product=a, lot_code="BATCH-1", expiry_date=date(2030, 5, 1))
    second = Lot.objects.create(product=a, lot_code="BATCH-2", expiry_date=date(2030, 5, 2))
    other = Lot.objects.create(product=b, lot_code="BATCH-1")
    result = SimpleNamespace(a=a, first=first)
    for state in RevisedPalletState.values:
        pallet = RevisedPallet.objects.create(
            code=f"TEST-{state}",
            state=state,
            receipt=receipt,
            category_code="DEMO_GENERAL",
            shipment=shipment if state in ("STAGED_OUT", "DISPATCHED") else None,
        )
        PalletLine.objects.create(pallet=pallet, lot=first, units=7)
        setattr(result, state.lower(), pallet)
    PalletLine.objects.create(pallet=result.stored, lot=second, units=12)
    PalletLine.objects.create(pallet=result.stored, lot=other, units=9007199254740993)
    Occupancy.objects.create(
        pallet=result.stored,
        location=Location.objects.get(code="B1"),
        started_at=timezone.now(),
    )
    return result


def test_catalog_create_validates_and_audits(revised, admin, client_for):
    api = client_for(admin)
    created = api.post(f"{ROOT}products/", PRODUCT)
    assert created.status_code == 201
    assert created.json()["category_code"] == "DEMO_GENERAL"
    assert created.json()["tracks_expiry"] is True
    assert created.json()["is_active"] is True
    event = AuditLog.objects.get()
    assert (event.actor_id, event.action, event.after["sku"]) == (
        admin.pk,
        "product_created",
        "SKU-01",
    )
    conflict = api.post(f"{ROOT}products/", PRODUCT)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "duplicate_sku"
    assert AuditLog.objects.count() == 1


def test_unexpected_integrity_error_is_not_reported_as_duplicate_sku(revised, admin, monkeypatch):
    catalog_services.create_product(admin, **PRODUCT)
    create = Product.objects.create

    def insert_invalid_product(**values):
        return create(**(values | {"sku": "OTHER-SKU", "display_name": ""}))

    monkeypatch.setattr(Product.objects, "create", insert_invalid_product)
    with pytest.raises(IntegrityError):
        catalog_services.create_product(admin, **PRODUCT)
    assert list(Product.objects.values_list("sku", flat=True)) == ["SKU-01"]
    assert AuditLog.objects.filter(action="product_created").count() == 1


@pytest.mark.parametrize(
    "bad_field", [{"category_code": "invalid category"}, {"tracks_expiry": "sometimes"}]
)
def test_invalid_projection_of_product_is_rejected(revised, admin, client_for, bad_field):
    assert client_for(admin).post(f"{ROOT}products/", PRODUCT | bad_field).status_code == 400
    with pytest.raises(InvalidCatalogValue):
        catalog_services.create_product(admin, **(PRODUCT | bad_field))
    assert not Product.objects.exists()


def test_deactivation_retains_balance_and_lot_relationship(stock, admin, client_for):
    api = client_for(admin)
    path = f"{ROOT}products/{stock.a.pk}/"
    for immutable in ("sku", "category_code", "tracks_expiry"):
        assert api.patch(path, {immutable: "new"}).status_code == 400
    response = api.patch(path, {"display_name": "Renamed", "is_active": False})
    assert response.status_code == 200
    assert response.json()["is_active"] is False
    assert api.patch(path, {"is_active": True}).status_code == 400
    event = AuditLog.objects.get()
    assert event.before == {"display_name": "A", "is_active": True}
    assert event.after == {"display_name": "Renamed", "is_active": False}
    rows = api.get(f"{ROOT}stock/", {"q": "COMP-A"}).json()["results"]
    assert any(row["state"] == "STORED" and row["on_hand_units"] == "7" for row in rows)
    lot = Lot.objects.get(pk=stock.first.pk)
    assert lot.product_id == stock.a.pk and lot.expiry_date == date(2030, 5, 1)
    with pytest.raises(InvalidReceiptLot, match="Inactive"):
        validate_receipt_lot(
            lot.product,
            pallet_category="DEMO_GENERAL",
            lot_code=lot.lot_code,
            expiry_date=lot.expiry_date,
        )


def test_receipt_validation_preserves_lot_expiry_and_scope(stock):
    a = stock.a
    lot = stock.first
    with pytest.raises(IntegrityError), transaction.atomic():
        Lot.objects.create(product=a, lot_code=lot.lot_code)
    with pytest.raises(InvalidReceiptLot, match="requires an expiry"):
        validate_receipt_lot(a, pallet_category=a.category_code, lot_code="NEW", expiry_date=None)
    with pytest.raises(InvalidReceiptLot, match="match the existing"):
        validate_receipt_lot(
            a, pallet_category=a.category_code, lot_code=lot.lot_code, expiry_date=date(2030, 5, 2)
        )
    with pytest.raises(InvalidReceiptLot, match="category must match"):
        validate_receipt_lot(
            a, pallet_category="OTHER", lot_code=lot.lot_code, expiry_date=lot.expiry_date
        )
    assert (
        validate_receipt_lot(
            a, pallet_category=a.category_code, lot_code=lot.lot_code, expiry_date=lot.expiry_date
        )
        == lot
    )
    before = Lot.objects.count()
    assert (
        validate_receipt_lot(
            a, pallet_category=a.category_code, lot_code="NEW", expiry_date=date(2030, 6, 1)
        )
        is None
    )
    assert Lot.objects.count() == before


@pytest.mark.parametrize("role", [Role.ADMIN, Role.AUDITOR, Role.TECHNICIAN])
def test_search_and_detail_distinguish_lifecycle_and_preserve_balances(
    stock, role, make_user, client_for
):
    api = client_for(make_user(role))

    def search(q):
        response = api.get(f"{ROOT}stock/", {"q": q})
        assert response.status_code == 200
        return response.json()["results"]

    by_sku = search("comp-a")
    assert len(by_sku) == 7
    assert sorted(row["units"] for row in by_sku if row["code"] == stock.stored.code) == ["12", "7"]
    by_lot = search("batch-1")
    assert len(by_lot) == 7
    assert len(search(stock.stored.code)) == 3
    assert search("not-present") == []
    for row in by_sku:
        on_hand = row["state"] in {"STAGED_IN", "STORED", "STAGED_OUT"}
        assert row["on_hand_units"] == (row["units"] if on_hand else "0")
        if row["state"] == "STORED":
            assert row["location_code"] == "B1"
        if row["state"] in {"STAGED_IN", "STAGED_OUT"}:
            assert row["location_code"] == "A1"
        if not on_hand:
            assert row["location_code"] is None
    detail = api.get(f"{ROOT}stock/pallet/", {"code": stock.dispatched.code}).json()
    assert detail["shipment_reference"] == "TEST-OUT"
    assert detail["receipt_reference"] == "TEST-IN"
    assert detail["lines"][0]["units"] == "7" and detail["lines"][0]["on_hand_units"] == "0"
    stored = api.get(f"{ROOT}stock/pallet/", {"code": stock.stored.code}).json()
    assert any(line["units"] == "9007199254740993" for line in stored["lines"])


def test_read_projection_uses_one_query_per_result_set(stock):
    with CaptureQueriesContext(connection) as queries:
        assert len(list(catalog_selectors.search_stock("TEST-"))) == 8
    assert len(queries) == 1
    with CaptureQueriesContext(connection) as queries:
        assert len(catalog_selectors.pallet_contents(stock.stored.code)["lines"]) == 3
    assert len(queries) == 1


@pytest.mark.parametrize("role", [Role.AUDITOR, Role.TECHNICIAN])
def test_non_admin_writes_are_denied(stock, role, make_user, client_for):
    user = make_user(role)
    api = client_for(user)
    assert api.post(f"{ROOT}products/", PRODUCT).status_code == 403
    assert api.patch(f"{ROOT}products/{stock.a.pk}/", {"is_active": False}).status_code == 403
    assert (
        api.patch(
            f"{ROOT}stock/pallet/?code={stock.stored.code}", {"handling_notes": "x"}
        ).status_code
        == 403
    )
    with pytest.raises(catalog_services.CatalogWriteDenied):
        catalog_services.update_pallet_metadata(user, code=stock.stored.code, handling_notes="x")


def test_metadata_only_write_and_audit_are_atomic(stock, admin, client_for, monkeypatch):
    api = client_for(admin)
    path = f"{ROOT}stock/pallet/?code={stock.stored.code}"
    for field in (
        "code",
        "category_code",
        "state",
        "units",
        "lot",
        "shipment",
        "receipt",
        "occupancy",
    ):
        assert api.patch(path, {field: "new"}).status_code == 400
    assert (
        api.patch(
            path, {"display_description": "Check packaging", "handling_notes": "Keep upright"}
        ).status_code
        == 204
    )
    event = AuditLog.objects.get()
    assert (event.actor_id, event.subject_id) == (admin.pk, stock.stored.pk)
    assert event.before == {"display_description": "", "handling_notes": ""}
    assert event.after == {
        "display_description": "Check packaging",
        "handling_notes": "Keep upright",
    }

    def fail(**kwargs):
        raise IntegrityError("audit unavailable")

    monkeypatch.setattr(AuditLog.objects, "create", fail)
    with pytest.raises(IntegrityError, match="audit unavailable"):
        catalog_services.update_pallet_metadata(
            admin, code=stock.stored.code, handling_notes="Changed"
        )
    stock.stored.refresh_from_db()
    assert stock.stored.handling_notes == "Keep upright"
    assert stock.stored.revision == 0 and stock.stored.state == "STORED"


def test_shipment_only_belongs_to_outbound_or_dispatched(stock):
    for state, shipment in (
        ("STAGED_OUT", None),
        ("DISPATCHED", None),
        ("STORED", stock.dispatched.shipment),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            RevisedPallet.objects.filter(pk=stock.stored.pk).update(state=state, shipment=shipment)


def test_legacy_mode_fences_new_endpoints(admin, client_for):
    api = client_for(admin)
    assert api.get("/api/v1/locations/").status_code == 200
    assert api.get(f"{ROOT}products/").status_code == 404
    assert api.post(f"{ROOT}products/", PRODUCT).status_code == 404
    assert api.get(f"{ROOT}stock/", {"q": "TEST"}).status_code == 404
    assert api.get(f"{ROOT}stock/pallet/", {"code": "TEST"}).status_code == 404

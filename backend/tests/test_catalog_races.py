import pytest
from django.db import connection

from tests.test_revised_layout_races import _wait_for_competing_write
from warehouse.catalog_services import DuplicateSku, create_product, update_pallet_metadata
from warehouse.mode import enable_revised_layout
from warehouse.models import AuditLog, Product, Receipt, RevisedPallet, RevisedPalletState, Shipment


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_concurrent_duplicate_sku_commits_one_product_and_audit(admin):
    if connection.vendor != "postgresql":
        pytest.skip("Requires independent PostgreSQL connections and a unique-index lock wait")
    enable_revised_layout()

    def create():
        return create_product(
            admin,
            sku="RACE-SKU",
            display_name="Test",
            category_code="DEMO_GENERAL",
            tracks_expiry=False,
        )

    def rejected():
        with pytest.raises(DuplicateSku):
            create()

    _wait_for_competing_write(create, rejected)
    assert Product.objects.filter(sku="RACE-SKU").count() == 1
    assert AuditLog.objects.filter(action="product_created").count() == 1


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_metadata_edit_waits_for_lifecycle_change_and_audits_current_values(admin):
    if connection.vendor != "postgresql":
        pytest.skip("Requires independent PostgreSQL connections and a pallet row lock")
    enable_revised_layout()
    pallet = RevisedPallet.objects.create(
        code="RACE-PALLET",
        state=RevisedPalletState.STAGED_IN,
        receipt=Receipt.objects.create(reference="RACE-RECEIPT"),
        category_code="DEMO_GENERAL",
    )
    shipment = Shipment.objects.create(reference="RACE-SHIPMENT")

    def change_state():
        RevisedPallet.objects.filter(pk=pallet.pk).update(
            state=RevisedPalletState.STAGED_OUT,
            shipment=shipment,
            revision=1,
            display_description="Previous editor description",
            handling_notes="Previous editor notes",
        )

    def edit_notes():
        update_pallet_metadata(admin, code=pallet.code, handling_notes="Keep upright")

    _wait_for_competing_write(change_state, edit_notes)
    pallet.refresh_from_db()
    assert (pallet.state, pallet.shipment_id, pallet.revision) == ("STAGED_OUT", shipment.pk, 1)
    assert pallet.display_description == "Previous editor description"
    assert pallet.handling_notes == "Keep upright"
    event = AuditLog.objects.get(action="pallet_metadata_updated")
    assert event.before == {"handling_notes": "Previous editor notes"}
    assert event.after == {"handling_notes": "Keep upright"}

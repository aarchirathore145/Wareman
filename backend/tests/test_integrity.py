import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from tests import test_catalog
from warehouse.integrity import unique_violation
from warehouse.models import Location, Occupancy, Product, RevisedPallet

revised = test_catalog.revised
stock = test_catalog.stock


@pytest.mark.parametrize("conflict", ["sku", "pallet_code", "rack", "pallet"])
def test_recognizes_real_unique_constraint_errors(stock, conflict):
    if conflict == "sku":
        model = Product
        constraint, column = "warehouse_product_sku_key", "sku"
        values = {"sku": stock.a.sku, "display_name": "Duplicate", "category_code": "DEMO_GENERAL"}
    elif conflict == "pallet_code":
        model = RevisedPallet
        constraint, column = "warehouse_revised_pallet_code_key", "code"
        values = {
            "code": stock.draft.code,
            "receipt": stock.draft.receipt,
            "category_code": stock.draft.category_code,
        }
    else:
        model = Occupancy
        constraint, column = (
            ("one_active_pallet_per_rack", "location_id")
            if conflict == "rack"
            else ("one_active_rack_per_pallet", "pallet_id")
        )
        values = {
            "pallet": stock.draft if conflict == "rack" else stock.stored,
            "location": Location.objects.get(code="B1" if conflict == "rack" else "B2"),
            "started_at": timezone.now(),
        }

    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        model.objects.create(**values)

    assert unique_violation(caught.value, model, {constraint: column}) == constraint
    unrelated = {"unrelated_constraint": "unrelated_column"}
    assert unique_violation(caught.value, model, unrelated) is None


@pytest.mark.django_db
def test_does_not_map_a_real_not_null_error_to_a_unique_conflict():
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        Product.objects.create(sku=None, display_name="Invalid", category_code="DEMO_GENERAL")

    assert unique_violation(caught.value, Product, {"warehouse_product_sku_key": "sku"}) is None

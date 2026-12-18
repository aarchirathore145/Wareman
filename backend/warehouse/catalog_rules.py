"""Catalog values and reusable validation for the future receipt command."""

import re
from datetime import date

from rest_framework import status

from core.exceptions import DomainError
from warehouse.models import Lot, Product

CATEGORY_CODE = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,31}")


class InvalidCatalogValue(DomainError):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "invalid_catalog_value"


class InvalidReceiptLot(InvalidCatalogValue):
    code = "invalid_receipt_lot"


def text_value(value: str, label: str, *, max_length: int | None = None, blank=False) -> str:
    if not isinstance(value, str) or "\0" in value:
        raise InvalidCatalogValue(f"Enter valid text for {label}.")
    value = value.strip()
    if (not value and not blank) or (max_length is not None and len(value) > max_length):
        raise InvalidCatalogValue(f"Enter a valid {label}.")
    return value


def normalize_category(value: str) -> str:
    return text_value(value, "category code", max_length=32).upper()


def validate_receipt_lot(
    locked_product: Product, *, pallet_category: str, lot_code: str, expiry_date: date | None
) -> Lot | None:
    """Validate against the caller's locked product before receiving writes anything."""
    if not locked_product.is_active:
        raise InvalidReceiptLot("Inactive products cannot be used for new receipts.")
    if locked_product.category_code != pallet_category:
        raise InvalidReceiptLot("The product category must match the pallet category.")
    lot_code = text_value(lot_code, "lot code", max_length=64)
    if expiry_date is not None and type(expiry_date) is not date:
        raise InvalidReceiptLot("Enter a valid expiry date.")
    if locked_product.tracks_expiry and expiry_date is None:
        raise InvalidReceiptLot("This product requires an expiry date.")
    existing = Lot.objects.filter(product=locked_product, lot_code=lot_code).first()
    if existing is not None and existing.expiry_date != expiry_date:
        raise InvalidReceiptLot("Expiry must match the existing lot.")
    return existing

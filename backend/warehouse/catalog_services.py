"""Authorized catalog writes and descriptive pallet changes."""

from sqlite3 import SQLITE_CONSTRAINT_UNIQUE

from django.db import IntegrityError, connection, transaction
from rest_framework import status

from accounts.models import User
from accounts.roles import Capability
from core.exceptions import DomainError
from warehouse.catalog_rules import (
    CATEGORY_CODE,
    InvalidCatalogValue,
    normalize_category,
    text_value,
)
from warehouse.mode import WarehouseMode, require_mode
from warehouse.models import AuditLog, Product, RevisedPallet


class CatalogWriteDenied(DomainError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "catalog_write_denied"
    default_message = "Only an active Administrator can edit the catalog or pallet metadata."


class DuplicateSku(DomainError):
    code = "duplicate_sku"
    default_message = "A product with this SKU already exists."
    field = "sku"


class CatalogRecordNotFound(DomainError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "catalog_record_not_found"
    default_message = "The requested record was not found."


def _authorize(actor: User) -> None:
    current = User.objects.filter(pk=actor.pk, is_active=True).first()
    if current is None or not current.has_capability(Capability.MANAGE_CATALOG):
        raise CatalogWriteDenied()


def _is_sku_conflict(error: IntegrityError) -> bool:
    cause = error.__cause__
    table = Product._meta.db_table
    if connection.vendor == "postgresql":
        diagnostics = getattr(cause, "diag", None)
        return (
            getattr(diagnostics, "sqlstate", None) == "23505"
            and diagnostics.table_name == table
            and diagnostics.constraint_name == "warehouse_product_sku_key"
        )
    if connection.vendor == "sqlite":
        return (
            getattr(cause, "sqlite_errorcode", None) == SQLITE_CONSTRAINT_UNIQUE
            and str(cause) == f"UNIQUE constraint failed: {table}.sku"
        )
    return False


def _audit(actor: User, record, action: str, before: dict, after: dict) -> None:
    AuditLog.objects.create(
        actor_id=actor.pk,
        subject_type=record._meta.model_name,
        subject_id=record.pk,
        action=action,
        before=before,
        after=after,
    )


@transaction.atomic
def create_product(
    actor: User,
    *,
    sku: str,
    display_name: str,
    category_code: str,
    tracks_expiry: bool,
    is_active: bool = True,
) -> Product:
    require_mode(WarehouseMode.REVISED)
    _authorize(actor)
    sku = text_value(sku, "SKU", max_length=64)
    display_name = text_value(display_name, "product name", max_length=120)
    category_code = normalize_category(category_code)
    if not CATEGORY_CODE.fullmatch(category_code):
        raise InvalidCatalogValue("Enter a valid category code.")
    if type(tracks_expiry) is not bool or type(is_active) is not bool:
        raise InvalidCatalogValue("Expiry tracking and active status must be boolean.")
    values = dict(
        sku=sku,
        display_name=display_name,
        category_code=category_code,
        tracks_expiry=tracks_expiry,
        is_active=is_active,
    )
    try:
        with transaction.atomic():
            product = Product.objects.create(**values)
    except IntegrityError as error:
        if _is_sku_conflict(error):
            raise DuplicateSku() from error
        raise
    _audit(actor, product, "product_created", {}, values)
    return product


def _save_changes(actor: User, record, action: str, changes: dict) -> None:
    changed = {field: value for field, value in changes.items() if getattr(record, field) != value}
    if not changed:
        return
    before = {field: getattr(record, field) for field in changed}
    for field, value in changed.items():
        setattr(record, field, value)
    record.save(update_fields=list(changed))
    _audit(actor, record, action, before, changed)


@transaction.atomic
def update_product(
    actor: User, *, product_id: int, display_name: str | None = None, is_active: bool | None = None
) -> Product:
    require_mode(WarehouseMode.REVISED)
    _authorize(actor)
    product = Product.objects.select_for_update().filter(pk=product_id).first()
    if product is None:
        raise CatalogRecordNotFound()
    _authorize(actor)
    changes = {}
    if display_name is not None:
        changes["display_name"] = text_value(display_name, "product name", max_length=120)
    if is_active is not None:
        if is_active is not False:
            raise InvalidCatalogValue("This operation only supports deactivation.")
        changes["is_active"] = False
    _save_changes(actor, product, "product_updated", changes)
    return product


@transaction.atomic
def update_pallet_metadata(
    actor: User,
    *,
    code: str,
    display_description: str | None = None,
    handling_notes: str | None = None,
) -> None:
    require_mode(WarehouseMode.REVISED)
    _authorize(actor)
    pallet = RevisedPallet.objects.select_for_update().filter(code=code).first()
    if pallet is None:
        raise CatalogRecordNotFound()
    _authorize(actor)
    changes = {
        field: text_value(value, field.replace("_", " "), blank=True)
        for field, value in (
            ("display_description", display_description),
            ("handling_notes", handling_notes),
        )
        if value is not None
    }
    _save_changes(actor, pallet, "pallet_metadata_updated", changes)

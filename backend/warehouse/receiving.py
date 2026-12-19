"""Draft paperwork and the external-to-dock receiving command."""

from dataclasses import dataclass, replace
from datetime import date
from sqlite3 import SQLITE_CONSTRAINT_UNIQUE
from typing import ClassVar

from django.db import IntegrityError, connection

from warehouse.catalog_rules import (
    CATEGORY_CODE,
    InvalidCatalogValue,
    normalize_category,
    text_value,
    validate_receipt_lot,
)
from warehouse.layout import TRANSFER_POINT_CODE
from warehouse.models import (
    Location,
    LocationKind,
    Lot,
    PalletLine,
    Product,
    Receipt,
    RevisedMovement,
    RevisedMovementAction,
    RevisedPallet,
    RevisedPalletState,
)
from warehouse.stock_operations import MovementPosting, StockEffects, StockRejected, Violation

BIGINT_MAX = (1 << 63) - 1


def _bounded_integer(value: int, label: str, minimum: int) -> int:
    if type(value) is not int or not minimum <= value <= BIGINT_MAX:
        raise InvalidCatalogValue(f"Enter a valid {label}.")
    return value


@dataclass(frozen=True)
class RegisterDraft:
    code: str
    receipt_reference: str
    category_code: str
    command_type: ClassVar[str] = "register_draft"
    rules: ClassVar[tuple] = ()

    def __post_init__(self):
        object.__setattr__(self, "code", text_value(self.code, "pallet code", max_length=32))
        object.__setattr__(
            self,
            "receipt_reference",
            text_value(self.receipt_reference, "receipt reference", max_length=64),
        )
        category = normalize_category(self.category_code)
        if not CATEGORY_CODE.fullmatch(category):
            raise InvalidCatalogValue("Enter a valid category code.")
        object.__setattr__(self, "category_code", category)

    def lock(self) -> None:
        # Neither identity exists yet. Their unique indexes arbitrate creation.
        return None

    def apply(self, state: None) -> StockEffects:
        receipt, _ = Receipt.objects.get_or_create(reference=self.receipt_reference)
        try:
            pallet = RevisedPallet.objects.create(
                code=self.code,
                category_code=self.category_code,
                receipt=receipt,
            )
        except IntegrityError as error:
            cause = error.__cause__
            diagnostic = getattr(cause, "diag", None)
            table = RevisedPallet._meta.db_table
            postgres_duplicate = (
                connection.vendor == "postgresql"
                and getattr(diagnostic, "sqlstate", None) == "23505"
                and diagnostic.table_name == table
                and diagnostic.constraint_name == "warehouse_revised_pallet_code_key"
            )
            sqlite_duplicate = (
                connection.vendor == "sqlite"
                and getattr(cause, "sqlite_errorcode", None) == SQLITE_CONSTRAINT_UNIQUE
                and str(cause) == f"UNIQUE constraint failed: {table}.code"
            )
            if postgres_duplicate or sqlite_duplicate:
                raise StockRejected(
                    Violation("pallet_code_reserved", "This pallet code is already reserved.")
                ) from error
            raise
        return StockEffects(
            pallet,
            {},
            {
                "state": pallet.state,
                "receipt_id": receipt.pk,
                "category_code": pallet.category_code,
            },
        )


@dataclass(frozen=True)
class LockedDraft:
    pallet: RevisedPallet | None
    expected_revision: int
    lines: tuple[PalletLine, ...] = ()
    products: dict[str, Product] | None = None

    def violation(self, code: str, message: str) -> Violation:
        return Violation(code, message, self.pallet.pk if self.pallet else 0)


def _current_draft(state: LockedDraft) -> Violation | None:
    pallet = state.pallet
    if pallet is None:
        return state.violation("pallet_not_found", "The pallet was not found.")
    if pallet.state != RevisedPalletState.DRAFT:
        return state.violation("pallet_not_draft", "Only an unconfirmed draft can be changed.")
    if pallet.revision != state.expected_revision:
        return state.violation(
            "stale_pallet_revision", "The pallet changed. Refresh it and try again."
        )
    return None


@dataclass(frozen=True)
class DraftCommand:
    code: str
    expected_revision: int

    def __post_init__(self):
        object.__setattr__(self, "code", text_value(self.code, "pallet code", max_length=32))
        _bounded_integer(self.expected_revision, "pallet revision", 0)

    def lock(self) -> LockedDraft:
        pallet = RevisedPallet.objects.select_for_update().filter(code=self.code).first()
        return LockedDraft(pallet, self.expected_revision)


def _lock_lines(state: LockedDraft, extra_sku: str | None = None) -> LockedDraft:
    if _current_draft(state):
        return state
    lines = tuple(state.pallet.lines.select_related("lot", "lot__product").order_by("pk"))
    skus = {extra_sku} if extra_sku is not None else {line.lot.product.sku for line in lines}
    products = {
        product.sku: product
        for product in Product.objects.select_for_update().filter(sku__in=skus).order_by("pk")
    }
    return replace(state, lines=lines, products=products)


def _eligible_lot(
    state: LockedDraft, sku: str, lot_code: str, expiry_date: date | None
) -> Lot | None:
    product = state.products.get(sku)
    if product is None:
        raise StockRejected(state.violation("sku_not_found", "The SKU was not found."))
    try:
        return validate_receipt_lot(
            product,
            pallet_category=state.pallet.category_code,
            lot_code=lot_code,
            expiry_date=expiry_date,
        )
    except InvalidCatalogValue as error:
        raise StockRejected(state.violation("invalid_receipt_lot", error.message)) from error


def _advance(pallet: RevisedPallet, state: RevisedPalletState) -> None:
    pallet.revision += 1
    pallet.state = state
    pallet.save(update_fields=["revision", "state"])


@dataclass(frozen=True)
class EditDraftLine(DraftCommand):
    sku: str
    lot_code: str
    units: int
    expiry_date: date | None = None
    line_id: int | None = None
    command_type: ClassVar[str] = "edit_draft_line"

    def __post_init__(self):
        super().__post_init__()
        for field in ("sku", "lot_code"):
            object.__setattr__(self, field, text_value(getattr(self, field), field, max_length=64))
        _bounded_integer(self.units, "receipt quantity", 1)
        if self.line_id is not None:
            _bounded_integer(self.line_id, "draft line identifier", 1)
        if self.expiry_date is not None and type(self.expiry_date) is not date:
            raise InvalidCatalogValue("Enter a valid expiry date.")

    def lock(self) -> LockedDraft:
        return _lock_lines(super().lock(), self.sku)

    def _valid_line(self, state: LockedDraft) -> Violation | None:
        if self.line_id is not None and all(line.pk != self.line_id for line in state.lines):
            return state.violation(
                "draft_line_not_found", "That line does not belong to this draft."
            )
        if any(
            line.pk != self.line_id
            and line.lot.product.sku == self.sku
            and line.lot.lot_code == self.lot_code
            for line in state.lines
        ):
            return state.violation(
                "duplicate_draft_lot", "This lot is already on the draft. Edit its existing line."
            )
        try:
            _eligible_lot(state, self.sku, self.lot_code, self.expiry_date)
        except StockRejected as error:
            return error.violation
        return None

    @property
    def rules(self):
        return (_current_draft, self._valid_line)

    def apply(self, state: LockedDraft) -> StockEffects:
        lot, _ = Lot.objects.get_or_create(
            product=state.products[self.sku],
            lot_code=self.lot_code,
            defaults={"expiry_date": self.expiry_date},
        )
        pallet = state.pallet
        line = next((line for line in state.lines if line.pk == self.line_id), None)
        before = {"revision": str(pallet.revision)}
        if line is None:
            line = PalletLine.objects.create(pallet=pallet, lot=lot, units=self.units)
        else:
            before.update(lot_id=line.lot_id, units=str(line.units))
            line.lot = lot
            line.units = self.units
            line.save(update_fields=["lot", "units"])
        _advance(pallet, RevisedPalletState.DRAFT)
        return StockEffects(
            pallet,
            before,
            {
                "revision": str(pallet.revision),
                "line_id": line.pk,
                "lot_id": lot.pk,
                "units": str(line.units),
            },
        )


@dataclass(frozen=True)
class ReceiveOperation(DraftCommand):
    receipt_reference: str
    command_type: ClassVar[str] = "receive"

    def __post_init__(self):
        super().__post_init__()
        object.__setattr__(
            self,
            "receipt_reference",
            text_value(self.receipt_reference, "receipt reference", max_length=64),
        )

    def lock(self) -> LockedDraft:
        return _lock_lines(super().lock())

    def _valid_receipt(self, state: LockedDraft) -> Violation | None:
        pallet = state.pallet
        if pallet.receipt.reference != self.receipt_reference:
            return state.violation(
                "receipt_reference_mismatch", "The inbound reference does not match the draft."
            )
        if not state.lines:
            return state.violation(
                "empty_pallet", "Add at least one item before confirming receipt."
            )
        if pallet.occupancies.filter(ended_at__isnull=True).exists():
            return state.violation(
                "draft_has_occupancy", "A draft cannot have an active rack assignment."
            )
        for line in state.lines:
            if line.units <= 0:
                return state.violation(
                    "invalid_receipt_quantity", "Each receipt line needs a positive quantity."
                )
            try:
                _eligible_lot(state, line.lot.product.sku, line.lot.lot_code, line.lot.expiry_date)
            except StockRejected as error:
                return error.violation
        return None

    @property
    def rules(self):
        return (_current_draft, self._valid_receipt)

    def apply(self, state: LockedDraft) -> StockEffects:
        # The fixed dock is a history endpoint and does not allocate a rack slot.
        dock = Location.objects.get(code=TRANSFER_POINT_CODE, kind=LocationKind.TRANSFER)
        pallet = state.pallet
        before = {"state": pallet.state, "revision": str(pallet.revision)}
        _advance(pallet, RevisedPalletState.STAGED_IN)
        movement = RevisedMovement(
            action=RevisedMovementAction.RECEIVE,
            destination=dock,
            receipt_id=pallet.receipt_id,
        )
        posting = MovementPosting(movement, [(line.lot_id, line.units) for line in state.lines])
        return StockEffects(
            pallet,
            before,
            {"state": pallet.state, "revision": str(pallet.revision)},
            posting,
        )


@dataclass(frozen=True)
class VoidDraft(DraftCommand):
    reason: str
    command_type: ClassVar[str] = "void_draft"
    rules: ClassVar[tuple] = (_current_draft,)

    def __post_init__(self):
        super().__post_init__()
        object.__setattr__(self, "reason", text_value(self.reason, "void reason", max_length=500))

    def apply(self, state: LockedDraft) -> StockEffects:
        pallet = state.pallet
        before = {"state": pallet.state, "revision": str(pallet.revision)}
        _advance(pallet, RevisedPalletState.VOID)
        return StockEffects(
            pallet,
            before,
            {
                "state": pallet.state,
                "revision": str(pallet.revision),
                "reason": self.reason,
            },
        )

"""Warehouse models for legacy operations and the separate inventory foundation.

The legacy tables enforce these invariants in the database:

* a storage location holds at most one in-stock pallet  (partial unique index)
* pallet numbers and barcodes are unique among in-stock pallets
* quantities are positive; ``status`` and ``unloaded_at`` always agree
* shuttle battery is within 0-100 %

Unloaded pallets are kept (status ``unloaded``) rather than deleted. That makes
the pallet table a complete lifecycle record from which historical occupancy is
computed, and lets a pallet number be reused once its pallet has left.

Revised pallets have their own tables for identity, balances and occupancy.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Exists, OuterRef, Prefetch, Q
from django.utils import timezone

from warehouse.layout import COLUMNS, ROWS

MAX_PALLET_QUANTITY: Final = 100_000


def validate_iana_timezone(value: str) -> None:
    try:
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValidationError("Enter a valid IANA time zone.", code="invalid_timezone") from exc


class Warehouse(models.Model):
    code = models.CharField(max_length=32, unique=True)
    revised_layout_enabled = models.BooleanField(default=False, editable=False)
    rows = models.SmallIntegerField(default=5)
    columns = models.SmallIntegerField(default=5)
    timezone = models.CharField(
        max_length=64, default="Asia/Kolkata", validators=[validate_iana_timezone]
    )

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(code__regex=r"\S"), name="warehouse_code_not_blank"),
            models.CheckConstraint(condition=Q(rows=5, columns=5), name="warehouse_grid_is_5_by_5"),
        ]

    def __str__(self) -> str:
        return self.code


class Zone(models.Model):
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="zones")
    code = models.CharField(max_length=32)
    occupied_slot_cap = models.SmallIntegerField()
    allowed_categories = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["warehouse", "code"], name="zone_unique_code"),
            models.CheckConstraint(condition=Q(code__regex=r"\S"), name="zone_code_not_blank"),
            models.CheckConstraint(
                condition=Q(occupied_slot_cap__gte=0), name="zone_slot_cap_nonnegative"
            ),
        ]

    def __str__(self) -> str:
        return self.code


# --------------------------------------------------------------------------- #
# Locations
# --------------------------------------------------------------------------- #
class LocationKind(models.TextChoices):
    TRANSFER = "transfer", "Transfer point"
    STORAGE = "storage", "Storage"


class LocationQuerySet(models.QuerySet["Location"]):
    def storage(self) -> LocationQuerySet:
        return self.filter(kind=LocationKind.STORAGE)

    def annotate_occupancy(self) -> LocationQuerySet:
        """Add a boolean ``is_occupied`` computed with a correlated EXISTS subquery."""
        stored_here = Pallet.objects.in_stock().filter(location=OuterRef("pk"))
        return self.annotate(is_occupied=Exists(stored_here))

    def free(self) -> LocationQuerySet:
        return self.storage().annotate_occupancy().filter(is_occupied=False)

    def with_current_pallet(self) -> LocationQuerySet:
        """Prefetch the in-stock pallet (if any) in one extra query for the whole grid."""
        return self.prefetch_related(
            Prefetch("pallets", queryset=Pallet.objects.in_stock(), to_attr="stored_pallets")
        )


class Location(models.Model):
    code = models.CharField(max_length=2, unique=True)
    column = models.CharField(max_length=1)
    row = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=16, choices=LocationKind.choices)
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="locations")
    zone = models.ForeignKey(
        Zone, on_delete=models.PROTECT, related_name="locations", null=True, blank=True
    )
    is_blocked = models.BooleanField(default=False)
    maintenance_reason = models.TextField(blank=True, default="")

    objects = LocationQuerySet.as_manager()

    class Meta:
        ordering = ["row", "column"]
        constraints = [
            models.UniqueConstraint(fields=["column", "row"], name="location_unique_cell"),
            models.CheckConstraint(
                condition=Q(column__in=COLUMNS) & Q(row__gte=ROWS[0]) & Q(row__lte=ROWS[-1]),
                name="location_within_grid",
            ),
            models.UniqueConstraint(
                fields=["warehouse", "code"], name="location_unique_warehouse_code"
            ),
            models.UniqueConstraint(
                fields=["warehouse", "column", "row"], name="location_unique_warehouse_cell"
            ),
            models.UniqueConstraint(
                fields=["warehouse"],
                condition=Q(kind=LocationKind.TRANSFER),
                name="location_one_dock_per_warehouse",
            ),
            models.CheckConstraint(
                condition=(
                    Q(kind=LocationKind.STORAGE, zone__isnull=False)
                    | Q(kind=LocationKind.TRANSFER, zone__isnull=True)
                ),
                name="location_zone_matches_kind",
            ),
            models.CheckConstraint(
                condition=(
                    Q(is_blocked=False, maintenance_reason="")
                    | Q(
                        kind=LocationKind.STORAGE,
                        is_blocked=True,
                        maintenance_reason__regex=r"\S",
                    )
                ),
                name="location_maintenance_state_valid",
            ),
        ]

    def __str__(self) -> str:
        return self.code

    @property
    def is_storage(self) -> bool:
        return self.kind == LocationKind.STORAGE

    @property
    def current_pallet(self) -> Pallet | None:
        """The in-stock pallet here, using the prefetch from ``with_current_pallet`` if present."""
        stored: list[Pallet] | None = getattr(self, "stored_pallets", None)
        if stored is not None:
            return stored[0] if stored else None
        return self.pallets.in_stock().first()


# --------------------------------------------------------------------------- #
# Pallets
# --------------------------------------------------------------------------- #
class PalletStatus(models.TextChoices):
    STORED = "stored", "In storage"
    UNLOADED = "unloaded", "Unloaded"


def stored_at(moment: datetime) -> Q:
    """Q expression: "this pallet was in stock at ``moment``" (events at ``moment`` included).

    Used by the occupancy-history aggregation. Current stock (``in_stock`` below)
    filters on ``status`` instead, which the partial unique indexes also use. The
    two agree because a CHECK constraint ties ``status`` to ``unloaded_at``.
    """
    return Q(loaded_at__lte=moment) & (Q(unloaded_at__isnull=True) | Q(unloaded_at__gt=moment))


class PalletQuerySet(models.QuerySet["Pallet"]):
    def in_stock(self) -> PalletQuerySet:
        return self.filter(status=PalletStatus.STORED)

    def search(self, term: str) -> PalletQuerySet:
        term = term.strip()
        if not term:
            return self
        return self.filter(
            Q(pallet_number__icontains=term)
            | Q(barcode__icontains=term)
            | Q(product_name__icontains=term)
            | Q(location__code__iexact=term)
        )


_IN_STOCK = Q(status=PalletStatus.STORED)


class Pallet(models.Model):
    pallet_number = models.CharField(max_length=32)
    barcode = models.CharField(max_length=64)
    product_name = models.CharField(max_length=120)
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(MAX_PALLET_QUANTITY)]
    )
    # For unloaded pallets this is the location they were last stored in.
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="pallets")
    status = models.CharField(
        max_length=16, choices=PalletStatus.choices, default=PalletStatus.STORED
    )
    loaded_at = models.DateTimeField(default=timezone.now)
    unloaded_at = models.DateTimeField(null=True, blank=True)
    #: Marks rows generated by ``seed_demo`` so sample data can be reset in isolation.
    is_sample = models.BooleanField(default=False, editable=False)

    objects = PalletQuerySet.as_manager()

    class Meta:
        ordering = ["-loaded_at", "-id"]
        indexes = [
            models.Index(fields=["status"], name="pallet_status_idx"),
            models.Index(fields=["loaded_at", "unloaded_at"], name="pallet_lifecycle_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["location"],
                condition=_IN_STOCK,
                name="pallet_one_per_location",
                violation_error_message="This storage location is already occupied.",
            ),
            models.UniqueConstraint(
                fields=["pallet_number"],
                condition=_IN_STOCK,
                name="pallet_number_unique_in_stock",
            ),
            models.UniqueConstraint(
                fields=["barcode"], condition=_IN_STOCK, name="pallet_barcode_unique_in_stock"
            ),
            models.CheckConstraint(condition=Q(quantity__gte=1), name="pallet_quantity_positive"),
            models.CheckConstraint(
                condition=(
                    Q(status=PalletStatus.STORED, unloaded_at__isnull=True)
                    | Q(status=PalletStatus.UNLOADED, unloaded_at__isnull=False)
                ),
                name="pallet_status_matches_unloaded_at",
            ),
            models.CheckConstraint(
                condition=Q(unloaded_at__isnull=True) | Q(unloaded_at__gte=models.F("loaded_at")),
                name="pallet_unloaded_after_loaded",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.pallet_number} ({self.get_status_display()})"

    @property
    def is_in_stock(self) -> bool:
        return self.status == PalletStatus.STORED


# --------------------------------------------------------------------------- #
# Shuttle
# --------------------------------------------------------------------------- #
class ShuttleStatus(models.TextChoices):
    IDLE = "idle", "Idle"
    CHARGING = "charging", "Charging"
    MAINTENANCE = "maintenance", "Maintenance"
    OFFLINE = "offline", "Offline"


class Shuttle(models.Model):
    #: Statuses in which the shuttle accepts transfer jobs.
    OPERATIONAL_STATUSES: Final = frozenset({ShuttleStatus.IDLE})
    MIN_OPERATING_BATTERY: Final = 10

    identifier = models.CharField(max_length=32, unique=True)
    status = models.CharField(
        max_length=16, choices=ShuttleStatus.choices, default=ShuttleStatus.IDLE
    )
    battery_percent = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    last_operation_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["identifier"]
        constraints = [
            models.CheckConstraint(
                condition=Q(battery_percent__gte=0) & Q(battery_percent__lte=100),
                name="shuttle_battery_range",
            ),
        ]

    def __str__(self) -> str:
        return self.identifier

    def unavailability_reason(self) -> str | None:
        """Why the shuttle cannot run a transfer right now, or ``None`` if it can."""
        if self.status not in self.OPERATIONAL_STATUSES:
            return f"Shuttle {self.identifier} is {self.get_status_display().lower()}."
        if self.battery_percent < self.MIN_OPERATING_BATTERY:
            return (
                f"Shuttle {self.identifier} battery is {self.battery_percent}% "
                f"(minimum {self.MIN_OPERATING_BATTERY}% to operate)."
            )
        return None


# --------------------------------------------------------------------------- #
# Movements (append-only audit log)
# --------------------------------------------------------------------------- #
class MovementKind(models.TextChoices):
    LOAD = "load", "Load"  # A1 -> storage location
    UNLOAD = "unload", "Unload"  # storage location -> A1 (leaves stock)


class Movement(models.Model):
    kind = models.CharField(max_length=16, choices=MovementKind.choices)
    pallet = models.ForeignKey(Pallet, on_delete=models.PROTECT, related_name="movements")
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="movements")
    shuttle = models.ForeignKey(Shuttle, on_delete=models.PROTECT, related_name="movements")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="movements",
    )
    occurred_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-occurred_at", "-id"]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} {self.pallet_id} @ {self.location_id}"


class Product(models.Model):
    sku = models.CharField(max_length=64, unique=True)
    display_name = models.CharField(max_length=120)
    category_code = models.CharField(max_length=32)
    tracks_expiry = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(sku__regex=r"\S", category_code__regex=r"\S"),
                name="product_identifiers_not_blank",
            ),
            models.CheckConstraint(
                condition=Q(display_name__regex=r"\S"), name="product_display_name_not_blank"
            ),
            models.CheckConstraint(
                condition=Q(category_code__regex=r"^[A-Z0-9][A-Z0-9_-]{0,31}$"),
                name="product_category_canonical",
            ),
        ]

    def __str__(self) -> str:
        return self.sku


class Lot(models.Model):
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="lots")
    lot_code = models.CharField(max_length=64)
    expiry_date = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["product", "lot_code"], name="lot_unique_product_code"),
            models.CheckConstraint(condition=Q(lot_code__regex=r"\S"), name="lot_code_not_blank"),
        ]
        indexes = [models.Index(fields=["expiry_date"], name="lot_expiry_date_idx")]

    def __str__(self) -> str:
        return self.lot_code


class Receipt(models.Model):
    reference = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(reference__regex=r"\S"), name="receipt_reference_not_blank"
            ),
        ]

    def __str__(self) -> str:
        return self.reference


class Shipment(models.Model):
    reference = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(reference__regex=r"\S"), name="shipment_reference_not_blank"
            ),
        ]

    def __str__(self) -> str:
        return self.reference


class RevisedPalletState(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    VOID = "VOID", "Void"
    STAGED_IN = "STAGED_IN", "Inbound staging"
    STORED = "STORED", "In storage"
    STAGED_OUT = "STAGED_OUT", "Outbound staging"
    DISPATCHED = "DISPATCHED", "Dispatched"


ON_HAND_PALLET_STATES = (
    RevisedPalletState.STAGED_IN,
    RevisedPalletState.STORED,
    RevisedPalletState.STAGED_OUT,
)
SHIPMENT_PALLET_STATES = (RevisedPalletState.STAGED_OUT, RevisedPalletState.DISPATCHED)


class RevisedPallet(models.Model):
    code = models.CharField(max_length=32, unique=True)
    state = models.CharField(
        max_length=16, choices=RevisedPalletState.choices, default=RevisedPalletState.DRAFT
    )
    revision = models.BigIntegerField(default=0)
    # An unspecified draft category is NULL. The state constraint rejects blank codes.
    category_code = models.CharField(max_length=32, null=True, blank=True)  # noqa: DJ001
    display_description = models.TextField(blank=True, default="")
    handling_notes = models.TextField(blank=True, default="")
    receipt = models.ForeignKey(Receipt, on_delete=models.PROTECT, related_name="pallets")
    shipment = models.ForeignKey(
        Shipment, on_delete=models.PROTECT, related_name="pallets", null=True, blank=True
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "warehouse_revised_pallet"
        constraints = [
            models.CheckConstraint(
                condition=Q(code__regex=r"\S"), name="revised_pallet_code_not_blank"
            ),
            models.CheckConstraint(
                condition=Q(state__in=RevisedPalletState.values), name="revised_pallet_valid_state"
            ),
            models.CheckConstraint(
                condition=Q(revision__gte=0), name="revised_pallet_revision_nonnegative"
            ),
            models.CheckConstraint(
                condition=(
                    Q(category_code__isnull=False, category_code__regex=r"\S")
                    | Q(
                        state__in=(RevisedPalletState.DRAFT, RevisedPalletState.VOID),
                        category_code__isnull=True,
                    )
                ),
                name="revised_pallet_category_matches_state",
            ),
            models.CheckConstraint(
                condition=(
                    Q(state__in=SHIPMENT_PALLET_STATES, shipment__isnull=False)
                    | (~Q(state__in=SHIPMENT_PALLET_STATES) & Q(shipment__isnull=True))
                ),
                name="revised_pallet_shipment_matches_state",
            ),
        ]
        indexes = [models.Index(fields=["state"], name="revised_pallet_state_idx")]

    def __str__(self) -> str:
        return self.code


class PalletLine(models.Model):
    pallet = models.ForeignKey(RevisedPallet, on_delete=models.PROTECT, related_name="lines")
    lot = models.ForeignKey(Lot, on_delete=models.PROTECT, related_name="pallet_lines")
    units = models.BigIntegerField()

    class Meta:
        db_table = "warehouse_revised_pallet_line"
        constraints = [
            models.UniqueConstraint(fields=["pallet", "lot"], name="pallet_line_unique_lot"),
            models.CheckConstraint(condition=Q(units__gte=0), name="pallet_line_units_nonnegative"),
        ]

    def __str__(self) -> str:
        return f"Pallet {self.pallet_id}, lot {self.lot_id}"


class Occupancy(models.Model):
    pallet = models.ForeignKey(RevisedPallet, on_delete=models.PROTECT, related_name="occupancies")
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="occupancies")
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "warehouse_revised_occupancy"
        constraints = [
            models.CheckConstraint(
                condition=Q(ended_at__isnull=True) | Q(ended_at__gte=models.F("started_at")),
                name="occupancy_end_at_or_after_start",
            ),
            models.UniqueConstraint(
                fields=["pallet"],
                condition=Q(ended_at__isnull=True),
                name="one_active_rack_per_pallet",
            ),
            models.UniqueConstraint(
                fields=["location"],
                condition=Q(ended_at__isnull=True),
                name="one_active_pallet_per_rack",
            ),
        ]
        indexes = [
            models.Index(fields=["pallet", "started_at"], name="occupancy_pallet_started_idx")
        ]

    def __str__(self) -> str:
        return f"Pallet {self.pallet_id} at location {self.location_id}"


class AuditOutcome(models.TextChoices):
    SUCCEEDED = "succeeded", "Succeeded"
    REJECTED = "rejected", "Rejected"


class AuditLog(models.Model):
    """Append-only business events."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="audit_events"
    )
    recorded_at = models.DateTimeField(default=timezone.now)
    action = models.CharField(max_length=64)
    subject_type = models.CharField(max_length=32)
    subject_id = models.PositiveBigIntegerField()
    outcome = models.CharField(
        max_length=16, choices=AuditOutcome.choices, default=AuditOutcome.SUCCEEDED
    )
    reason_code = models.CharField(max_length=64, blank=True, default="")
    reason = models.TextField(blank=True, default="")
    public_reference = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(outcome__in=AuditOutcome.values), name="audit_outcome_known"
            ),
            models.CheckConstraint(
                condition=~Q(outcome=AuditOutcome.REJECTED) | Q(reason_code__regex=r"\S"),
                name="audit_rejection_has_reason",
            ),
        ]
        indexes = [
            models.Index(fields=["recorded_at", "id"], name="audit_time_idx"),
            models.Index(fields=["actor", "recorded_at", "id"], name="audit_actor_time_idx"),
            models.Index(fields=["subject_type", "subject_id"], name="audit_subject_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.action} for {self.subject_type} {self.subject_id}"


class OperationStatus(models.TextChoices):
    READY = "ready", "Ready"
    REJECTION_PENDING = "rejection_pending", "Rejection pending"
    SUCCEEDED = "succeeded", "Succeeded"
    REJECTED = "rejected", "Rejected"


class OperationRequest(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_key = models.UUIDField()
    command_type = models.CharField(max_length=64)
    fingerprint = models.CharField(max_length=64)
    status = models.CharField(
        max_length=20, choices=OperationStatus.choices, default=OperationStatus.READY
    )
    claimed_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True)
    result_payload = models.JSONField(null=True)
    pending_rejection = models.JSONField(null=True)
    rejection_audit = models.OneToOneField(AuditLog, on_delete=models.PROTECT, null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["actor", "request_key"], name="operation_unique_actor_key"
            ),
            models.CheckConstraint(
                name="operation_outcome_matches_status",
                condition=(
                    Q(
                        status=OperationStatus.READY,
                        finished_at__isnull=True,
                        result_payload__isnull=True,
                        pending_rejection__isnull=True,
                        rejection_audit__isnull=True,
                    )
                    | Q(
                        status=OperationStatus.REJECTION_PENDING,
                        finished_at__isnull=True,
                        result_payload__isnull=True,
                        pending_rejection__isnull=False,
                        rejection_audit__isnull=True,
                    )
                    | Q(
                        status=OperationStatus.SUCCEEDED,
                        finished_at__isnull=False,
                        result_payload__isnull=False,
                        pending_rejection__isnull=True,
                        rejection_audit__isnull=True,
                    )
                    | Q(
                        status=OperationStatus.REJECTED,
                        finished_at__isnull=False,
                        result_payload__isnull=False,
                        pending_rejection__isnull=True,
                        rejection_audit__isnull=False,
                    )
                ),
            ),
        ]

    def __str__(self) -> str:
        return f"{self.command_type} request {self.pk} ({self.status})"


class RevisedMovementAction(models.TextChoices):
    RECEIVE = "receive", "Receive"
    LOAD = "load", "Load"
    TRANSFER = "transfer", "Transfer"
    UNLOAD = "unload", "Unload"
    RETURN = "return", "Return to rack"
    DISPATCH = "dispatch", "Dispatch"


class RevisedMovement(models.Model):
    pallet = models.ForeignKey(RevisedPallet, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    occurred_at = models.DateTimeField(default=timezone.now)
    action = models.CharField(max_length=16, choices=RevisedMovementAction.choices)
    source = models.ForeignKey(Location, on_delete=models.PROTECT, null=True, related_name="+")
    destination = models.ForeignKey(Location, on_delete=models.PROTECT, null=True, related_name="+")
    receipt = models.ForeignKey(Receipt, on_delete=models.PROTECT, null=True)
    shipment = models.ForeignKey(Shipment, on_delete=models.PROTECT, null=True)
    operation_request = models.OneToOneField(OperationRequest, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(
                        action=RevisedMovementAction.RECEIVE,
                        source__isnull=True,
                        destination__isnull=False,
                        receipt__isnull=False,
                        shipment__isnull=True,
                    )
                    | Q(
                        action=RevisedMovementAction.LOAD,
                        source__isnull=False,
                        destination__isnull=False,
                        receipt__isnull=False,
                        shipment__isnull=True,
                    )
                    | Q(
                        action=RevisedMovementAction.TRANSFER,
                        source__isnull=False,
                        destination__isnull=False,
                        receipt__isnull=True,
                        shipment__isnull=True,
                    )
                    | Q(
                        action__in=(RevisedMovementAction.UNLOAD, RevisedMovementAction.RETURN),
                        source__isnull=False,
                        destination__isnull=False,
                        receipt__isnull=True,
                        shipment__isnull=False,
                    )
                    | Q(
                        action=RevisedMovementAction.DISPATCH,
                        source__isnull=False,
                        destination__isnull=True,
                        receipt__isnull=True,
                        shipment__isnull=False,
                    )
                ),
                name="revised_movement_action_shape",
            ),
            models.CheckConstraint(
                condition=Q(source__isnull=True)
                | Q(destination__isnull=True)
                | ~Q(source=models.F("destination")),
                name="revised_movement_distinct_endpoints",
            ),
        ]
        indexes = [
            models.Index(
                fields=["pallet", "occurred_at", "id"], name="revised_move_pallet_time_idx"
            ),
            models.Index(fields=["occurred_at", "id"], name="revised_move_time_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.action} for pallet {self.pallet_id}"


class CountStatus(models.TextChoices):
    OPEN = "open", "Open"
    SUBMITTED = "submitted", "Submitted"


class StockCount(models.Model):
    pallet = models.ForeignKey(RevisedPallet, on_delete=models.PROTECT)
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    opened_at = models.DateTimeField(default=timezone.now)
    pallet_revision = models.PositiveBigIntegerField()
    status = models.CharField(max_length=12, choices=CountStatus.choices, default=CountStatus.OPEN)
    submitted_at = models.DateTimeField(null=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+"
    )

    class Meta:
        indexes = [
            models.Index(fields=["pallet", "opened_at", "id"], name="stock_count_pallet_time")
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    status=CountStatus.OPEN, submitted_at__isnull=True, submitted_by__isnull=True
                )
                | Q(
                    status=CountStatus.SUBMITTED,
                    submitted_at__isnull=False,
                    submitted_by__isnull=False,
                ),
                name="stock_count_submission_shape",
            ),
        ]

    def __str__(self):
        return f"Stock count {self.pk}"


class CountLine(models.Model):
    count = models.ForeignKey(StockCount, on_delete=models.PROTECT, related_name="lines")
    lot = models.ForeignKey(Lot, on_delete=models.PROTECT)
    expected_units = models.PositiveBigIntegerField()
    observed_units = models.PositiveBigIntegerField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["count", "lot"], name="stock_count_lot_unique"),
        ]

    def __str__(self):
        return f"Count {self.count_id}, lot {self.lot_id}"


class AdjustmentStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"


class Adjustment(models.Model):
    pallet = models.ForeignKey(RevisedPallet, on_delete=models.PROTECT)
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    count = models.ForeignKey(StockCount, on_delete=models.PROTECT, null=True)
    expected_revision = models.PositiveBigIntegerField()
    requested_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(
        max_length=12, choices=AdjustmentStatus.choices, default=AdjustmentStatus.PENDING
    )
    request_reason = models.TextField()
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True)
    review_reason = models.TextField(blank=True, default="")

    class Meta:
        indexes = [
            models.Index(fields=["status", "requested_at", "id"], name="adjustment_status_time")
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(request_reason__regex=r"\S"),
                name="adjustment_request_reason",
            ),
            models.CheckConstraint(
                condition=Q(
                    status=AdjustmentStatus.PENDING,
                    reviewer__isnull=True,
                    reviewed_at__isnull=True,
                    review_reason="",
                )
                | (
                    Q(
                        status=AdjustmentStatus.APPROVED,
                        reviewer__isnull=False,
                        reviewed_at__isnull=False,
                    )
                    & ~Q(reviewer=models.F("requester"))
                )
                | Q(
                    status=AdjustmentStatus.REJECTED,
                    reviewer__isnull=False,
                    reviewed_at__isnull=False,
                    review_reason__regex=r"\S",
                ),
                name="adjustment_review_shape",
            ),
        ]

    def __str__(self):
        return f"Adjustment {self.pk}"


class AdjustmentLine(models.Model):
    adjustment = models.ForeignKey(Adjustment, on_delete=models.PROTECT, related_name="lines")
    lot = models.ForeignKey(Lot, on_delete=models.PROTECT)
    units_delta = models.BigIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["adjustment", "lot"], name="adjustment_lot_unique"),
            models.CheckConstraint(condition=~Q(units_delta=0), name="adjustment_delta_nonzero"),
        ]

    def __str__(self):
        return f"Adjustment {self.adjustment_id}, lot {self.lot_id}"


class StockLedgerEntry(models.Model):
    pallet = models.ForeignKey(RevisedPallet, on_delete=models.PROTECT)
    lot = models.ForeignKey(Lot, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    posted_at = models.DateTimeField(default=timezone.now)
    units_delta = models.BigIntegerField()
    movement = models.ForeignKey(RevisedMovement, on_delete=models.PROTECT, null=True)
    adjustment = models.ForeignKey(Adjustment, on_delete=models.PROTECT, null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~Q(units_delta=0), name="stock_ledger_delta_nonzero"),
            models.UniqueConstraint(
                fields=["movement", "lot"],
                condition=Q(movement__isnull=False),
                name="stock_ledger_movement_lot",
            ),
            models.UniqueConstraint(
                fields=["adjustment", "lot"],
                condition=Q(adjustment__isnull=False),
                name="stock_ledger_adjustment_lot",
            ),
            models.CheckConstraint(
                condition=Q(movement__isnull=False, adjustment__isnull=True)
                | Q(movement__isnull=True, adjustment__isnull=False),
                name="stock_ledger_single_source",
            ),
        ]
        indexes = [
            models.Index(
                fields=["pallet", "lot", "posted_at", "id"], name="stock_ledger_balance_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"Posting {self.pk} for pallet {self.pallet_id}, lot {self.lot_id}"

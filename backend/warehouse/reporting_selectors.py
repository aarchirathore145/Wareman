"""Authoritative reporting projections from one database snapshot."""

from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from django.db import connection, transaction
from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.utils import timezone

from warehouse.calendar import warehouse_date, warehouse_timezone
from warehouse.history_selectors import audit_events, local_date_window, movements
from warehouse.models import ON_HAND_PALLET_STATES, AuditOutcome, PalletLine, RevisedPalletState
from warehouse.revised_selectors import warehouse_snapshot


@contextmanager
def report_snapshot():
    """Keep every projection in this response on the same database snapshot."""
    if connection.in_atomic_block or not connection.get_autocommit():
        raise RuntimeError("Reporting requires an autocommit caller.")
    with transaction.atomic(durable=True):
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                cursor.execute("SELECT statement_timestamp()")
                captured_at = cursor.fetchone()[0]
        else:
            # Start SQLite's read snapshot before timestamping it.
            warehouse_timezone()
            captured_at = timezone.now()
        yield captured_at


@dataclass(frozen=True)
class ReportPeriod:
    start: date
    end: date
    location: str

    @classmethod
    def from_filters(cls, data, captured_at):
        end = data.get("end") or warehouse_date(captured_at)
        start = data.get("start") or end - timedelta(days=min(6, end.toordinal() - 2))
        return cls(start, end, data.get("location", "").upper())


def inventory_rows(search: str = ""):
    lines = PalletLine.objects.select_related("pallet", "lot__product").filter(
        pallet__state__in=ON_HAND_PALLET_STATES,
        units__gt=0,
    )
    if search:
        lines = lines.filter(
            Q(pallet__code__icontains=search)
            | Q(lot__product__sku__icontains=search)
            | Q(lot__lot_code__icontains=search)
        )
    return lines.order_by("lot__product__sku", "lot__lot_code", "pallet__code")


@dataclass
class InventorySubtotal:
    rack_units: int = 0
    dock_units: int = 0
    pallets: set[int] = field(default_factory=set)

    def add(self, line: PalletLine) -> None:
        if line.pallet.state == RevisedPalletState.STORED:
            self.rack_units += line.units
        else:
            self.dock_units += line.units
        self.pallets.add(line.pallet_id)

    def totals(self) -> dict:
        # Browser number values cannot represent quantities above 2**53 exactly.
        return {
            "units": str(self.rack_units + self.dock_units),
            "rack_units": str(self.rack_units),
            "dock_units": str(self.dock_units),
            "pallet_count": len(self.pallets),
        }


def inventory_summary(search: str) -> dict:
    total = InventorySubtotal()
    products = defaultdict(InventorySubtotal)
    lots = defaultdict(InventorySubtotal)
    for line in inventory_rows(search).iterator(chunk_size=1000):
        product = line.lot.product
        total.add(line)
        products[product.sku, product.display_name].add(line)
        lots[product.sku, product.display_name, line.lot.lot_code, line.lot.expiry_date].add(line)
    return {
        "total": total.totals(),
        "products": [
            {"sku": sku, "product_name": name, **subtotal.totals()}
            for (sku, name), subtotal in products.items()
        ],
        "lots": [
            {
                "sku": sku,
                "product_name": name,
                "lot_code": lot,
                "expiry_date": expiry,
                **subtotal.totals(),
            }
            for (sku, name, lot, expiry), subtotal in lots.items()
        ],
    }


def period_movements(period: ReportPeriod):
    rows = local_date_window(movements(), "occurred_at", period.start, period.end)
    if period.location:
        rows = rows.filter(Q(source__code=period.location) | Q(destination__code=period.location))
    return rows


def dashboard_snapshot(actor, data, captured_at) -> dict:
    period = ReportPeriod.from_filters(data, captured_at)
    grid = warehouse_snapshot(actor)
    trends = (
        period_movements(period)
        .annotate(day=TruncDate("occurred_at", tzinfo=ZoneInfo(warehouse_timezone())))
        .values("day", "action")
        .annotate(count=Count("pk"))
        .order_by("day", "action")
    )
    rejections = (
        local_date_window(audit_events(), "recorded_at", period.start, period.end)
        .filter(outcome=AuditOutcome.REJECTED)
        .values("reason_code")
        .annotate(count=Count("pk"))
        .order_by("-count", "reason_code")
    )
    # Recent activity covers the warehouse; location only filters the movement trend.
    recent = movements().order_by("-occurred_at", "-pk")[:12]
    return {
        "snapshot_at": captured_at,
        "map": grid,
        "inventory": inventory_summary(data.get("search", "")),
        "period": period,
        "trends": list(trends),
        "recent": list(recent),
        "rejections": list(rejections),
    }

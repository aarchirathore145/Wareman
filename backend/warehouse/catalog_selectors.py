"""Authoritative revised balances, with one projected row per pallet and lot."""

from django.db.models import BigIntegerField, Case, F, OuterRef, Q, Subquery, Value, When

from warehouse.catalog_services import CatalogRecordNotFound
from warehouse.layout import TRANSFER_POINT_CODE
from warehouse.models import ON_HAND_PALLET_STATES, Occupancy, RevisedPallet, RevisedPalletState

PALLET_FIELDS = (
    "code",
    "revision",
    "state",
    "category_code",
    "display_description",
    "handling_notes",
    "receipt_reference",
    "shipment_reference",
    "location_code",
)
LINE_FIELDS = (
    "sku",
    "product_name",
    "lot_code",
    "expiry_date",
    "units",
    "on_hand_units",
)


def _pallet_rows():
    active_rack = Occupancy.objects.filter(pallet_id=OuterRef("pk"), ended_at__isnull=True).values(
        "location__code"
    )
    return RevisedPallet.objects.annotate(
        location_code=Case(
            When(state=RevisedPalletState.STORED, then=Subquery(active_rack)),
            When(
                state__in=(RevisedPalletState.STAGED_IN, RevisedPalletState.STAGED_OUT),
                then=Value(TRANSFER_POINT_CODE),
            ),
        ),
        sku=F("lines__lot__product__sku"),
        product_name=F("lines__lot__product__display_name"),
        lot_code=F("lines__lot__lot_code"),
        expiry_date=F("lines__lot__expiry_date"),
        units=F("lines__units"),
        on_hand_units=Case(
            When(state__in=ON_HAND_PALLET_STATES, then=F("lines__units")),
            default=Value(0),
            output_field=BigIntegerField(),
        ),
    ).order_by("code", "lines__pk")


def search_stock(query: str):
    return (
        _pallet_rows()
        .filter(Q(code__icontains=query) | Q(sku__icontains=query) | Q(lot_code__icontains=query))
        .values("code", "state", "location_code", *LINE_FIELDS)
    )


def pallet_contents(code: str) -> dict:
    rows = list(
        _pallet_rows()
        .filter(code=code)
        .annotate(
            receipt_reference=F("receipt__reference"), shipment_reference=F("shipment__reference")
        )
        .values(*PALLET_FIELDS, *LINE_FIELDS)
    )
    if not rows:
        raise CatalogRecordNotFound()
    return {
        **{field: rows[0][field] for field in PALLET_FIELDS},
        "lines": [
            {field: row[field] for field in LINE_FIELDS}
            for row in rows
            if row["lot_code"] is not None
        ],
    }


def dock_queue(state: RevisedPalletState) -> list[dict]:
    """Project queue membership, references and itemization in one statement."""
    rows = (
        _pallet_rows()
        .filter(state=state)
        .annotate(
            receipt_reference=F("receipt__reference"),
            shipment_reference=F("shipment__reference"),
            line_id=F("lines__pk"),
        )
        .values(
            "code",
            "state",
            "revision",
            "category_code",
            "receipt_reference",
            "shipment_reference",
            "line_id",
            *LINE_FIELDS,
        )
    )
    pallets = {}
    for row in rows:
        code = row["code"]
        if code not in pallets:
            pallets[code] = {
                field: row[field]
                for field in (
                    "code",
                    "state",
                    "revision",
                    "category_code",
                    "receipt_reference",
                    "shipment_reference",
                )
            } | {"lines": []}
        if row["line_id"] is not None:
            pallets[code]["lines"].append(
                {field: row[field] for field in LINE_FIELDS} | {"line_id": row["line_id"]}
            )
    return list(pallets.values())

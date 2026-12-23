"""Read-only history projections with visibility applied at the query boundary."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db.models import Q
from rest_framework.exceptions import PermissionDenied

from accounts.roles import Capability
from warehouse.calendar import warehouse_timezone
from warehouse.models import (
    ON_HAND_PALLET_STATES,
    Adjustment,
    AuditLog,
    RevisedMovement,
    RevisedPalletState,
)


def movements():
    return RevisedMovement.objects.select_related(
        "actor",
        "pallet",
        "source",
        "destination",
        "receipt",
        "shipment",
    )


def pallet_timeline(actor, code: str):
    rows = movements().filter(pallet__code=code)
    if not actor.has_capability(Capability.VIEW_WAREHOUSE_HISTORY):
        if not actor.has_capability(Capability.OPERATE_STOCK):
            raise PermissionDenied("You cannot inspect pallet movement history.")
        # The pallet state and actor predicate are evaluated in the movement SELECT.
        rows = rows.filter(
            Q(pallet__state__in=ON_HAND_PALLET_STATES)
            | Q(pallet__state=RevisedPalletState.DISPATCHED, actor_id=actor.pk)
        )
    return rows.order_by("occurred_at", "pk")


def local_date_window(queryset, field: str, start: date | None, end: date | None):
    if start is None and end is None:
        return queryset
    zone = ZoneInfo(warehouse_timezone())
    if start is not None:
        queryset = queryset.filter(**{f"{field}__gte": datetime.combine(start, time.min, zone)})
    if end is not None:
        queryset = queryset.filter(
            **{f"{field}__lt": datetime.combine(end + timedelta(days=1), time.min, zone)}
        )
    return queryset


def audit_events():
    return AuditLog.objects.select_related("actor")


def count_trace(count_id: int):
    linked = Adjustment.objects.filter(count_id=count_id).values("pk")
    return (
        audit_events()
        .filter(
            Q(subject_type="stockcount", subject_id=count_id)
            | Q(subject_type="adjustment", subject_id__in=linked)
        )
        .order_by("recorded_at", "pk")
    )


def adjustment_trace(adjustment_id: int):
    return (
        audit_events()
        .filter(subject_type="adjustment", subject_id=adjustment_id)
        .order_by(
            "recorded_at",
            "pk",
        )
    )

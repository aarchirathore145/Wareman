"""Shared warehouse-local dates for expiry rules and time filters."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.utils import timezone

from warehouse.models import Warehouse

UPCOMING_EXPIRY_DAYS = 30


def warehouse_timezone() -> str:
    return Warehouse.objects.values_list("timezone", flat=True).get()


def warehouse_date(moment: datetime, timezone_name: str | None = None) -> date:
    return timezone.localtime(moment, ZoneInfo(timezone_name or warehouse_timezone())).date()

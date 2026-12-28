"""Roles, capabilities and the single mapping between them.

Authorization questions are always phrased as capabilities ("may this user
operate stock?") rather than role checks ("is this user a technician or an
admin?"). Adding a role or re-shaping a role's responsibilities is then a
one-line change here, and the frontend picks it up via ``/auth/me/``.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from django.db import models


class Role(models.TextChoices):
    ADMIN = "admin", "Admin"
    AUDITOR = "auditor", "Auditor"
    TECHNICIAN = "technician", "Technician"


class Capability(StrEnum):
    MANAGE_USERS = "manage_users"
    MANAGE_WAREHOUSE = "manage_warehouse"
    MANAGE_CATALOG = "manage_catalog"
    OPERATE_STOCK = "operate_stock"
    REVIEW_ADJUSTMENTS = "review_adjustments"
    VIEW_DASHBOARD = "view_dashboard"
    VIEW_WAREHOUSE_HISTORY = "view_warehouse_history"


ROLE_CAPABILITIES: Final[Mapping[str, frozenset[Capability]]] = MappingProxyType(
    {
        Role.ADMIN: frozenset(Capability),  # every capability
        Role.AUDITOR: frozenset(
            {Capability.VIEW_DASHBOARD, Capability.VIEW_WAREHOUSE_HISTORY}
        ),  # read-only
        Role.TECHNICIAN: frozenset({Capability.OPERATE_STOCK}),
    }
)

"""Recognize named unique-constraint conflicts on the supported databases."""

from collections.abc import Mapping
from sqlite3 import SQLITE_CONSTRAINT_UNIQUE

from django.db import IntegrityError, connection
from django.db.models import Model

POSTGRES_UNIQUE_VIOLATION = "23505"


def unique_violation(
    error: IntegrityError, model: type[Model], constraints: Mapping[str, str]
) -> str | None:
    """Return the listed constraint that ``error`` violated, or None for any other failure.

    ``constraints`` maps each PostgreSQL constraint name to the column SQLite reports for it.
    """
    cause = error.__cause__
    table = model._meta.db_table
    if connection.vendor == "postgresql":
        diagnostics = getattr(cause, "diag", None)
        if (
            getattr(diagnostics, "sqlstate", None) == POSTGRES_UNIQUE_VIOLATION
            and diagnostics.table_name == table
            and diagnostics.constraint_name in constraints
        ):
            return diagnostics.constraint_name
        return None
    if (
        connection.vendor == "sqlite"
        and getattr(cause, "sqlite_errorcode", None) == SQLITE_CONSTRAINT_UNIQUE
    ):
        for constraint, column in constraints.items():
            if str(cause) == f"UNIQUE constraint failed: {table}.{column}":
                return constraint
    return None

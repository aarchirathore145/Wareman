from sqlite3 import SQLITE_CONSTRAINT_NOTNULL, SQLITE_CONSTRAINT_UNIQUE
from types import SimpleNamespace

import pytest
from django.db import IntegrityError

from warehouse import integrity
from warehouse.integrity import POSTGRES_UNIQUE_VIOLATION, unique_violation
from warehouse.models import Occupancy

TABLE = Occupancy._meta.db_table
CONSTRAINTS = {
    "one_active_pallet_per_rack": "location_id",
    "one_active_rack_per_pallet": "pallet_id",
}


class SqliteCause(Exception):
    def __init__(self, message: str, errorcode: int):
        super().__init__(message)
        self.sqlite_errorcode = errorcode


class PostgresCause(Exception):
    def __init__(self, diagnostics: SimpleNamespace):
        super().__init__("duplicate key value violates unique constraint")
        self.diag = diagnostics


def integrity_error(cause: Exception | None) -> IntegrityError:
    error = IntegrityError("integrity failure")
    error.__cause__ = cause
    return error


def postgres_error(constraint: str, *, table=TABLE, sqlstate=POSTGRES_UNIQUE_VIOLATION):
    diagnostics = SimpleNamespace(sqlstate=sqlstate, table_name=table, constraint_name=constraint)
    return integrity_error(PostgresCause(diagnostics))


@pytest.fixture
def vendor(monkeypatch):
    def use(name: str) -> None:
        monkeypatch.setattr(integrity, "connection", SimpleNamespace(vendor=name))

    return use


@pytest.mark.parametrize("constraint", list(CONSTRAINTS))
def test_postgres_reports_a_listed_unique_constraint(vendor, constraint):
    vendor("postgresql")
    assert unique_violation(postgres_error(constraint), Occupancy, CONSTRAINTS) == constraint


@pytest.mark.parametrize(
    "error",
    [
        postgres_error("unlisted_unique_constraint"),
        postgres_error("one_active_pallet_per_rack", table="warehouse_other"),
        postgres_error("one_active_pallet_per_rack", sqlstate="23503"),
        integrity_error(None),
    ],
    ids=["unlisted constraint", "other table", "foreign key violation", "no diagnostics"],
)
def test_postgres_ignores_other_integrity_failures(vendor, error):
    vendor("postgresql")
    assert unique_violation(error, Occupancy, CONSTRAINTS) is None


@pytest.mark.parametrize(("constraint", "column"), list(CONSTRAINTS.items()))
def test_sqlite_maps_the_reported_column_to_its_constraint(vendor, constraint, column):
    vendor("sqlite")
    cause = SqliteCause(f"UNIQUE constraint failed: {TABLE}.{column}", SQLITE_CONSTRAINT_UNIQUE)
    assert unique_violation(integrity_error(cause), Occupancy, CONSTRAINTS) == constraint


@pytest.mark.parametrize(
    "cause",
    [
        SqliteCause(f"UNIQUE constraint failed: {TABLE}.started_at", SQLITE_CONSTRAINT_UNIQUE),
        SqliteCause(
            "UNIQUE constraint failed: warehouse_other.location_id", SQLITE_CONSTRAINT_UNIQUE
        ),
        SqliteCause(f"NOT NULL constraint failed: {TABLE}.location_id", SQLITE_CONSTRAINT_NOTNULL),
        SqliteCause(f"UNIQUE constraint failed: {TABLE}.location_id", SQLITE_CONSTRAINT_NOTNULL),
        None,
    ],
    ids=["unlisted column", "other table", "not-null violation", "other error code", "no cause"],
)
def test_sqlite_ignores_other_integrity_failures(vendor, cause):
    vendor("sqlite")
    assert unique_violation(integrity_error(cause), Occupancy, CONSTRAINTS) is None


def test_other_databases_never_report_a_known_conflict(vendor):
    vendor("mysql")
    error = postgres_error("one_active_pallet_per_rack")
    assert unique_violation(error, Occupancy, CONSTRAINTS) is None

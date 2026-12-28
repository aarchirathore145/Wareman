from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection

from accounts.demo import DEMO_ACCOUNTS
from accounts.models import User
from accounts.roles import Role
from warehouse.ledger import reconcile_ledger
from warehouse.mode import WarehouseMode, warehouse_mode
from warehouse.models import (
    AuditLog,
    PalletLine,
    RevisedPallet,
    RevisedPalletState,
    StockLedgerEntry,
)

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)


def test_demo_is_replayable_and_reconciles_receipts_adjustments_and_dispatch(
    monkeypatch, settings, client_for
):
    settings.DEBUG = True
    database = str(connection.settings_dict["NAME"])
    for spec in DEMO_ACCOUNTS:
        monkeypatch.setenv(spec.password_var, "test-disposable-phrase-only")
    with pytest.raises(CommandError, match="confirm the exact name"):
        call_command("seed_revised_demo", confirm_database="incorrect", stdout=StringIO())
    assert warehouse_mode() == WarehouseMode.LEGACY

    call_command("seed_revised_demo", confirm_database=database, stdout=StringIO())
    assert set(RevisedPallet.objects.values_list("state", flat=True)) == {
        RevisedPalletState.STAGED_IN,
        RevisedPalletState.STORED,
        RevisedPalletState.STAGED_OUT,
        RevisedPalletState.DISPATCHED,
        RevisedPalletState.VOID,
    }
    assert StockLedgerEntry.objects.filter(adjustment__isnull=False, units_delta=-1).exists()
    assert StockLedgerEntry.objects.filter(movement__action="dispatch", units_delta=-12).exists()
    assert AuditLog.objects.filter(reason_code="same_rack").count() == 1
    assert reconcile_ledger() == []

    existing = list(StockLedgerEntry.objects.order_by("pk").values_list("pk", "units_delta"))
    call_command("seed_revised_demo", confirm_database=database, stdout=StringIO())
    assert (
        list(StockLedgerEntry.objects.order_by("pk").values_list("pk", "units_delta")) == existing
    )
    assert AuditLog.objects.filter(reason_code="same_rack").count() == 1

    auditor = User.objects.get(role=Role.AUDITOR)
    report = client_for(auditor).get("/api/v1/reports/dashboard/").json()
    assert report["inventory"]["total"] == {
        "units": "35",
        "rack_units": "11",
        "dock_units": "24",
        "pallet_count": 3,
    }

    PalletLine.objects.filter(pallet__code="WM-DEMO-RACK").update(units=10)
    stderr = StringIO()
    with pytest.raises(CommandError, match="1 pallet-lot balance differences"):
        call_command("reconcile_stock_ledger", stderr=stderr)
    assert "WM-DEMO-RACK / WM-DEMO-PART / DEMO-BATCH: on hand 10, ledger 11" in stderr.getvalue()
    assert PalletLine.objects.get(pallet__code="WM-DEMO-RACK").units == 10


@pytest.mark.parametrize("invalid_password", [None, "short"])
def test_demo_credentials_failure_preserves_mode_and_accounts(
    invalid_password, monkeypatch, settings
):
    settings.DEBUG = True
    for spec in DEMO_ACCOUNTS:
        monkeypatch.setenv(spec.password_var, "test-disposable-phrase-only")
    auditor = next(spec for spec in DEMO_ACCOUNTS if spec.role == Role.AUDITOR)
    if invalid_password is None:
        monkeypatch.delenv(auditor.password_var)
    else:
        monkeypatch.setenv(auditor.password_var, invalid_password)

    with pytest.raises(CommandError, match=auditor.password_var):
        call_command(
            "seed_revised_demo",
            confirm_database=str(connection.settings_dict["NAME"]),
            stdout=StringIO(),
        )

    assert warehouse_mode() == WarehouseMode.LEGACY
    assert not User.objects.exists()
    assert not RevisedPallet.objects.exists()

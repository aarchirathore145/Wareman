from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep

import pytest
from django.db import connection, connections, transaction

from warehouse import layout_services, services
from warehouse.mode import LegacyInventoryPresent, WarehouseModeUnavailable, enable_revised_layout
from warehouse.models import AuditLog, Location, Movement, Pallet, Zone

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)


@pytest.fixture(autouse=True)
def _postgresql():
    if connection.vendor != "postgresql":
        pytest.skip("These configuration races require PostgreSQL row locks")


def _wait_for_competing_write(first, second):
    backend_pid = Queue()

    def run_second():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                backend_pid.put(cursor.fetchone()[0])
            return second()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            first()
            future = pool.submit(run_second)
            pid = backend_pid.get(timeout=5)
            deadline = monotonic() + 5
            with connection.cursor() as cursor:
                while monotonic() < deadline:
                    cursor.execute("SELECT pg_blocking_pids(%s)", [pid])
                    if cursor.fetchone()[0]:
                        break
                    if future.done():
                        pytest.fail("The second write finished without waiting for the lock.")
                    sleep(0.01)
                else:
                    pytest.fail("The second write never reached a lock wait.")
        return future.result(timeout=5)


def test_two_zone_edits_serialize_and_audit_locked_before_state(admin):
    enable_revised_layout()

    def set_cap(cap):
        layout_services.update_zone(admin, code="DEMO_NORTH", occupied_slot_cap=cap)

    _wait_for_competing_write(lambda: set_cap(4), lambda: set_cap(2))
    first, second = AuditLog.objects.filter(action="zone_configured").order_by("pk")
    assert first.before["occupied_slot_cap"] == 9
    assert first.after == second.before
    assert (
        second.after["occupied_slot_cap"]
        == Zone.objects.get(code="DEMO_NORTH").occupied_slot_cap
        == 2
    )


def test_maintenance_and_zone_edits_use_the_same_zone_lock(admin):
    enable_revised_layout()

    def duplicate_block():
        with pytest.raises(layout_services.LayoutChangeConflict):
            layout_services.block_rack(admin, code="B1", reason="Second request")

    _wait_for_competing_write(
        lambda: layout_services.block_rack(admin, code="B1", reason="Inspection"),
        duplicate_block,
    )
    _wait_for_competing_write(
        lambda: layout_services.update_zone(admin, code="DEMO_NORTH", occupied_slot_cap=0),
        lambda: layout_services.reopen_rack(admin, code="B1"),
    )
    assert AuditLog.objects.filter(action="rack_blocked").count() == 1
    assert AuditLog.objects.filter(action="rack_reopened").count() == 1
    assert not Location.objects.get(code="B1").is_blocked


@pytest.mark.parametrize("activate_first", [True, False])
def test_activation_serializes_with_legacy_stock_writes(admin, activate_first):
    command = services.LoadCommand(
        pallet_number="LEGACY-ONLY",
        barcode="LEGACY-BC",
        product_name="Synthetic fixture",
        quantity=1,
        location_code="B1",
    )

    def load():
        services.load_pallet(command, actor=admin)

    if activate_first:

        def rejected_load():
            with pytest.raises(WarehouseModeUnavailable):
                load()

        _wait_for_competing_write(enable_revised_layout, rejected_load)
        assert not Pallet.objects.exists() and not Movement.objects.exists()
    else:

        def rejected_activation():
            with pytest.raises(LegacyInventoryPresent):
                enable_revised_layout()

        _wait_for_competing_write(load, rejected_activation)
        assert Pallet.objects.count() == Movement.objects.count() == 1

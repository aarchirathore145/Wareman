"""Attach the existing grid to the isolated demo warehouse and its zones."""

from django.db import migrations

from ._foundation_rollback import require_empty_revised_foundation

COLUMNS = ("A", "B", "C", "D", "E")
DOCK_CODE = "A1"
DEMO_WAREHOUSE_CODE = "DEMO"
DEMO_ZONE_LAYOUT = (
    ("DEMO_NORTH", (1, 2), 9),
    ("DEMO_SOUTH", (3, 4, 5), 15),
)


def link_demo_layout(apps, schema_editor):
    alias = schema_editor.connection.alias
    locations = apps.get_model("warehouse", "Location").objects.using(alias)
    warehouses = apps.get_model("warehouse", "Warehouse").objects.using(alias)
    zones = apps.get_model("warehouse", "Zone").objects.using(alias)

    expected_grid = {
        (f"{column}{row}", column, row, "transfer" if f"{column}{row}" == DOCK_CODE else "storage")
        for column in COLUMNS
        for row in range(1, 6)
    }
    existing_grid = set(locations.values_list("code", "column", "row", "kind"))
    if existing_grid != expected_grid:
        raise RuntimeError("Expected the original 5×5 location grid with A1 as its only dock.")

    warehouse = warehouses.create(
        code=DEMO_WAREHOUSE_CODE, rows=5, columns=5, timezone="Asia/Kolkata"
    )
    for code, rows, cap in DEMO_ZONE_LAYOUT:
        zone = zones.create(
            warehouse=warehouse,
            code=code,
            occupied_slot_cap=cap,
            allowed_categories=["DEMO_GENERAL"],
        )
        locations.filter(kind="storage", row__in=rows).update(warehouse=warehouse, zone=zone)

    locations.filter(code=DOCK_CODE).update(
        warehouse=warehouse, zone=None, is_blocked=False, maintenance_reason=""
    )


def unlink_demo_layout(apps, schema_editor):
    require_empty_revised_foundation(apps, schema_editor)
    alias = schema_editor.connection.alias
    warehouses = apps.get_model("warehouse", "Warehouse").objects.using(alias)
    zones = apps.get_model("warehouse", "Zone").objects.using(alias)
    locations = apps.get_model("warehouse", "Location").objects.using(alias)
    warehouse = warehouses.get(code=DEMO_WAREHOUSE_CODE)
    locations.filter(warehouse=warehouse).update(warehouse=None, zone=None)
    zones.filter(warehouse=warehouse, code__in=[code for code, _, _ in DEMO_ZONE_LAYOUT]).delete()
    warehouse.delete(using=alias)


class Migration(migrations.Migration):
    dependencies = [("warehouse", "0003_revised_inventory_foundation")]
    operations = [migrations.RunPython(link_demo_layout, unlink_demo_layout)]

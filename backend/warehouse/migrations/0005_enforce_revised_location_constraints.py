"""Verify the seeded layout before making location rules mandatory."""

from collections import Counter

from django.db import migrations, models
from django.db.models import Q

from ._foundation_rollback import require_empty_revised_foundation


def validate_demo_layout(apps, schema_editor):
    alias = schema_editor.connection.alias
    locations = apps.get_model("warehouse", "Location").objects.using(alias)
    warehouse = apps.get_model("warehouse", "Warehouse").objects.using(alias).get(code="DEMO")
    zones = apps.get_model("warehouse", "Zone").objects.using(alias).filter(warehouse=warehouse)

    if locations.count() != 25 or locations.filter(warehouse=warehouse).count() != 25:
        raise RuntimeError("Expected all 25 locations to belong to the demo warehouse.")

    docks = list(locations.filter(kind="transfer").values_list("code", "zone_id", "is_blocked"))
    if docks != [("A1", None, False)]:
        raise RuntimeError("Expected A1 to be the only dock, unblocked and without a zone.")

    rack_counts = Counter(locations.filter(kind="storage").values_list("zone_id", flat=True))
    zone_caps = dict(zones.values_list("id", "occupied_slot_cap"))
    if sum(rack_counts.values()) != 24 or not rack_counts.keys() <= zone_caps.keys():
        raise RuntimeError("Expected 24 racks assigned to zones in the demo warehouse.")

    if any(not 0 <= cap <= rack_counts[zone_id] for zone_id, cap in zone_caps.items()):
        raise RuntimeError("Each demo zone cap must fit its assigned rack count.")


class Migration(migrations.Migration):
    dependencies = [("warehouse", "0004_seed_demo_warehouse_layout")]
    operations = [
        migrations.RunPython(validate_demo_layout, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="location",
            name="warehouse",
            field=models.ForeignKey(
                to="warehouse.warehouse", on_delete=models.PROTECT, related_name="locations"
            ),
        ),
        migrations.AddConstraint(
            model_name="location",
            constraint=models.UniqueConstraint(
                fields=["warehouse", "code"], name="location_unique_warehouse_code"
            ),
        ),
        migrations.AddConstraint(
            model_name="location",
            constraint=models.UniqueConstraint(
                fields=["warehouse", "column", "row"], name="location_unique_warehouse_cell"
            ),
        ),
        migrations.AddConstraint(
            model_name="location",
            constraint=models.UniqueConstraint(
                fields=["warehouse"],
                condition=Q(kind="transfer"),
                name="location_one_dock_per_warehouse",
            ),
        ),
        migrations.AddConstraint(
            model_name="location",
            constraint=models.CheckConstraint(
                condition=(
                    Q(kind="storage", zone__isnull=False) | Q(kind="transfer", zone__isnull=True)
                ),
                name="location_zone_matches_kind",
            ),
        ),
        migrations.AddConstraint(
            model_name="location",
            constraint=models.CheckConstraint(
                condition=(
                    Q(is_blocked=False, maintenance_reason="")
                    | Q(kind="storage", is_blocked=True, maintenance_reason__regex=r"\S")
                ),
                name="location_maintenance_state_valid",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, require_empty_revised_foundation),
    ]

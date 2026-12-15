"""Frozen rollback check shared by warehouse migrations 0003–0005."""


def require_empty_revised_foundation(apps, schema_editor):
    alias = schema_editor.connection.alias
    # Pallets require receipts, and pallet lines require lots belonging to products.
    for model_name in ("Product", "Receipt"):
        if apps.get_model("warehouse", model_name).objects.using(alias).exists():
            raise RuntimeError(
                "Cannot roll back the inventory foundation while revised product or receipt "
                "records exist."
            )

from django.db import migrations, models


def refuse_revised_downgrade(apps, schema_editor):
    warehouses = apps.get_model("warehouse", "Warehouse").objects
    if warehouses.using(schema_editor.connection.alias).filter(revised_layout_enabled=True).exists():
        raise RuntimeError("Cannot remove the legacy writer fence from a revised warehouse.")


class Migration(migrations.Migration):
    dependencies = [("warehouse", "0006_account_audit_log")]

    operations = [
        migrations.AddField(
            model_name="warehouse",
            name="revised_layout_enabled",
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.RunPython(migrations.RunPython.noop, refuse_revised_downgrade),
    ]

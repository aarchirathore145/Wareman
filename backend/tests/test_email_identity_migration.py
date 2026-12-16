import pytest
from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

LEGACY = ("accounts", "0001_initial")
EMAIL = ("accounts", "0002_email_identity_and_sessions")


def migrate(target):
    executor = MigrationExecutor(connection)
    executor.migrate([target])
    return executor.loader.project_state([target]).apps.get_model("accounts", "User")


@pytest.fixture
def legacy_users():
    model = migrate(LEGACY)
    try:
        yield model.objects
    finally:
        model.objects.filter(username__startswith="migration-").delete()
        migrate(EMAIL)


def test_migration_preserves_user_id_and_password_hash(legacy_users):
    digest = make_password("example-pass-for-migrations")
    user = legacy_users.create(
        username="migration-original",
        email="  Old.User@Example.Test  ",
        password=digest,
    )
    new_users = migrate(EMAIL).objects
    migrated = new_users.get(pk=user.pk)
    assert (migrated.username, migrated.email, migrated.password) == (
        "migration-original",
        "old.user@example.test",
        digest,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        new_users.create(username="migration-duplicate", email=migrated.email)


def test_migration_reports_missing_and_colliding_emails_without_changes(legacy_users):
    first = legacy_users.create(username="migration-first", email="Duplicate@Example.Test")
    second = legacy_users.create(username="migration-second", email=" duplicate@example.test ")
    missing = legacy_users.create(username="migration-no-email", email="")
    invalid = legacy_users.create(username="migration-invalid", email="not-an-email")
    valid = legacy_users.create(username="migration-valid", email="Unchanged@Example.Test")
    with pytest.raises(RuntimeError) as failure:
        migrate(EMAIL)
    message = str(failure.value)
    assert f"user IDs: [{missing.pk}, {invalid.pk}]" in message
    assert f"user IDs: [{first.pk}, {second.pk}]" in message
    assert legacy_users.get(pk=valid.pk).email == "Unchanged@Example.Test"
    assert legacy_users.get(pk=first.pk).email == "Duplicate@Example.Test"
    assert legacy_users.get(pk=missing.pk).email == ""
    assert "example.test" not in message.lower()

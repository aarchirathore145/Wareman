from datetime import UTC, date, datetime

import pytest
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError

from accounts.validators import PasswordPolicyValidator
from core.exceptions import api_exception_handler
from warehouse.calendar import warehouse_date
from warehouse.catalog_rules import InvalidCatalogValue, text_value
from warehouse.receiving_views import BigIntegerText
from warehouse.reporting_csv import spreadsheet_value
from warehouse.stock_operations import BIGINT_MAX


@pytest.mark.parametrize("exception", [ValidationError, DjangoValidationError])
def test_validation_without_a_field_returns_the_actual_message(exception):
    response = api_exception_handler(exception("Provide a valid value."), {})

    assert response.status_code == 400
    assert response.data == {
        "error": {"code": "validation_error", "message": "Provide a valid value."}
    }


def test_validation_keeps_nested_field_paths_and_prefers_the_object_error():
    error = ValidationError(
        {
            "non_field_errors": ["Invalid count."],
            "detail": ["Fallback message."],
            "lines": [{"units": ["Use whole units."]}],
        }
    )
    response = api_exception_handler(error, {})

    assert response.data["error"] == {
        "code": "validation_error",
        "message": "Invalid count.",
        "fields": {"lines.0.units": ["Use whole units."]},
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [("0", 0), ("9007199254740993", 9_007_199_254_740_993), (str(BIGINT_MAX), BIGINT_MAX)],
)
def test_decimal_strings_preserve_exact_units(value, expected):
    assert BigIntegerText().run_validation(value) == expected


@pytest.mark.parametrize("value", [12, True, "1.2", "1e3", "-1", str(BIGINT_MAX + 1)])
def test_unsigned_http_quantities_reject_out_of_contract_values(value):
    with pytest.raises(ValidationError):
        BigIntegerText().run_validation(value)


@pytest.mark.parametrize("value", ["=1+1", " +1", "-1", "@SUM(A1)", "\ttext", "\ntext"])
def test_csv_treats_spreadsheet_expressions_as_text(value):
    assert spreadsheet_value(value) == "'" + value


@pytest.mark.parametrize("value", ["SKU-1", "", None, -3])
def test_csv_preserves_plain_fields_and_native_numbers(value):
    assert spreadsheet_value(value) == value


@pytest.mark.parametrize(
    ("instant", "expected"),
    [
        (datetime(2026, 1, 1, 18, 29, 59, tzinfo=UTC), date(2026, 1, 1)),
        (datetime(2026, 1, 1, 18, 30, tzinfo=UTC), date(2026, 1, 2)),
    ],
)
def test_warehouse_day_changes_at_local_midnight(instant, expected):
    assert warehouse_date(instant, "Asia/Kolkata") == expected


def test_catalog_text_trims_outer_whitespace_before_checking_length():
    assert text_value(" SKU ", "SKU", max_length=3) == "SKU"


@pytest.mark.parametrize("value", ["sku\0", "    ", "ABCD", 17])
def test_catalog_text_rejects_invalid_input(value):
    with pytest.raises(InvalidCatalogValue):
        text_value(value, "SKU", max_length=3)


@pytest.mark.parametrize(
    ("password", "code"),
    [("x" * 129, "password_too_long"), ("demo\u00a0password", "password_whitespace")],
)
def test_password_policy_rejects_length_and_unicode_whitespace(password, code):
    with pytest.raises(DjangoValidationError) as error:
        PasswordPolicyValidator().validate(password)

    assert error.value.code == code


def test_password_policy_accepts_maximum_length():
    PasswordPolicyValidator().validate("x" * 128)

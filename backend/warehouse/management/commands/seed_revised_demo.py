"""Build demonstration inventory through authorized application commands."""

import os
from datetime import timedelta
from uuid import NAMESPACE_URL, uuid5

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from accounts.demo import DEMO_ACCOUNTS, DemoAccountError, Outcome, ensure_demo_accounts
from accounts.models import User
from accounts.roles import Role
from warehouse.calendar import warehouse_date
from warehouse.catalog_services import create_product
from warehouse.mode import LegacyInventoryPresent, enable_revised_layout
from warehouse.models import Lot, Product, Receipt, RevisedPallet
from warehouse.placement import DispatchOperation, LoadOperation, TransferOperation, UnloadOperation
from warehouse.receiving import EditDraftLine, ReceiveOperation, RegisterDraft, VoidDraft
from warehouse.stock_control import (
    ApproveAdjustment,
    LotQuantity,
    OpenCount,
    RequestAdjustment,
    SubmitCount,
)
from warehouse.stock_operations import execute_stock_operation

CATEGORY = "DEMO_GENERAL"
SKU = "WM-DEMO-PART"
PALLETS = ("WM-DEMO-RACK", "WM-DEMO-IN", "WM-DEMO-OUT", "WM-DEMO-SENT", "WM-DEMO-VOID")


def submit(actor, command, *, expected_rejection=None):
    key = uuid5(NAMESPACE_URL, f"wareman-demo/{command.command_type}/{command.code}")
    result = execute_stock_operation(command, actor=actor, request_key=key)
    if result.rejected:
        reason = result.payload["error"]
        if reason["code"] == expected_rejection:
            return result
        raise CommandError(
            f"Demo {command.command_type} failed for {command.code}: {reason['message']}"
        )
    if expected_rejection is not None:
        raise CommandError(f"Demo operation should have been rejected for {command.code}.")
    return result


def receive(actor, code, receipt, expiry):
    submit(actor, RegisterDraft(code, receipt, CATEGORY))
    submit(actor, EditDraftLine(code, 0, SKU, "DEMO-BATCH", 12, expiry))
    submit(actor, ReceiveOperation(code, 1, receipt))


def demo_actors():
    if any(not os.environ.get(spec.password_var) for spec in DEMO_ACCOUNTS):
        raise CommandError(
            "Set EVAL_ADMIN_PASSWORD, EVAL_TECHNICIAN_PASSWORD and EVAL_AUDITOR_PASSWORD."
        )
    try:
        accounts = ensure_demo_accounts()
    except DemoAccountError as error:
        raise CommandError(str(error)) from error
    return {
        account.role: User.objects.get(username=account.username)
        for account in accounts
        if account.outcome != Outcome.SKIPPED
    }


class Command(BaseCommand):
    help = "Provision the revised demo flow in an explicitly confirmed DEBUG database."

    def add_arguments(self, parser):
        parser.add_argument("--confirm-database", required=True)

    def handle(self, *args, **options):
        if not settings.DEBUG or options["confirm_database"] != str(
            connection.settings_dict["NAME"]
        ):
            raise CommandError("Use DEBUG and confirm the exact name of a disposable database.")
        if (
            RevisedPallet.objects.exclude(code__in=PALLETS).exists()
            or Product.objects.exclude(sku=SKU).exists()
        ):
            raise CommandError("Use a fresh database or an untouched Wareman demo dataset.")
        # Reject invalid account settings without leaving the warehouse mode changed.
        try:
            with transaction.atomic():
                enable_revised_layout()
                accounts = demo_actors()
        except LegacyInventoryPresent as error:
            raise CommandError(error.message) from error
        admin, tech = accounts[Role.ADMIN], accounts[Role.TECHNICIAN]
        if not Product.objects.filter(sku=SKU).exists():
            create_product(
                admin,
                sku=SKU,
                display_name="Demo component",
                category_code=CATEGORY,
                tracks_expiry=True,
            )

        receipt = "DEMO-RECEIPT"
        first = Receipt.objects.filter(reference=receipt).first()
        today = warehouse_date(first.created_at if first else timezone.now())
        expiry = today + timedelta(days=21)
        rack, inbound, outbound, sent, void = PALLETS
        for code in (rack, inbound, outbound, sent):
            receive(tech, code, receipt, expiry)

        submit(tech, LoadOperation(rack, 2, "B1"))
        submit(tech, TransferOperation(rack, 3, "B1", "B1"), expected_rejection="same_rack")
        count_id = int(submit(tech, OpenCount(rack, 3)).payload["subject_id"])
        lot_id = Lot.objects.get(product__sku=SKU, lot_code="DEMO-BATCH").pk
        submit(tech, SubmitCount(rack, count_id, (LotQuantity(lot_id, 11),)))
        request = submit(
            tech,
            RequestAdjustment(
                rack,
                3,
                "One unit damaged in demo inspection",
                (LotQuantity(lot_id, -1),),
                count_id,
            ),
        )
        submit(admin, ApproveAdjustment(rack, int(request.payload["subject_id"])))

        submit(tech, LoadOperation(outbound, 2, "C1"))
        submit(tech, UnloadOperation(outbound, 3, "C1", "DEMO-OUTBOUND"))
        submit(tech, LoadOperation(sent, 2, "D1"))
        submit(tech, UnloadOperation(sent, 3, "D1", "DEMO-DISPATCH"))
        submit(tech, DispatchOperation(sent, 4, "DEMO-DISPATCH"))
        submit(tech, RegisterDraft(void, receipt, CATEGORY))
        submit(tech, VoidDraft(void, 0, "Shipment paperwork cancelled in demo"))
        self.stdout.write(
            self.style.SUCCESS(
                "Revised demo ready: stored, inbound, outbound, dispatched and voided pallets."
            )
        )

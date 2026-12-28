"""HTTP input and output for revised draft commands and dock queues."""

from django.db import transaction
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.roles import Capability
from accounts.serializers import ApiErrorSerializer
from warehouse.catalog_selectors import dock_queue
from warehouse.catalog_serializers import StockLineSerializer, StrictCatalogWrite
from warehouse.mode import WarehouseMode
from warehouse.mode_views import WarehouseModeView
from warehouse.models import RevisedPalletState
from warehouse.receiving import (
    EditDraftLine,
    ReceiveOperation,
    RegisterDraft,
    VoidDraft,
)
from warehouse.stock_operations import BIGINT_MAX, execute_stock_operation

ERRORS = {code: ApiErrorSerializer for code in (400, 401, 403, 404, 409)}
QUEUES = {
    "draft": RevisedPalletState.DRAFT,
    "inbound": RevisedPalletState.STAGED_IN,
    "outbound": RevisedPalletState.STAGED_OUT,
}


class BigIntegerText(serializers.RegexField):
    """HTTP uses decimal strings to keep browser quantities and revisions exact."""

    def __init__(self, *, minimum=0, **kwargs):
        self.minimum = minimum
        pattern = r"^-?[0-9]{1,19}$" if minimum < 0 else r"^[0-9]{1,19}$"
        super().__init__(regex=pattern, **kwargs)

    def to_internal_value(self, data):
        if not isinstance(data, str):
            raise serializers.ValidationError("Enter a decimal string.")
        return super().to_internal_value(data)

    def run_validation(self, data=serializers.empty):
        number = int(super().run_validation(data))
        if not self.minimum <= number <= BIGINT_MAX:
            raise serializers.ValidationError("The integer is out of range.")
        return number


class RegisterDraftSerializer(StrictCatalogWrite):
    request_key = serializers.UUIDField()
    code = serializers.CharField(max_length=32)
    category_code = serializers.CharField(max_length=32)
    receipt_reference = serializers.CharField(max_length=64)


class PalletCommandSerializer(StrictCatalogWrite):
    request_key = serializers.UUIDField()
    code = serializers.CharField(max_length=32)
    expected_revision = BigIntegerText()


class EditDraftLineSerializer(PalletCommandSerializer):
    sku = serializers.CharField(max_length=64)
    lot_code = serializers.CharField(max_length=64)
    units = BigIntegerText(minimum=1)
    expiry_date = serializers.DateField(required=False, allow_null=True)
    line_id = BigIntegerText(minimum=1, required=False)


class ReceiveSerializer(PalletCommandSerializer):
    receipt_reference = serializers.CharField(max_length=64)


class VoidDraftSerializer(PalletCommandSerializer):
    reason = serializers.CharField(max_length=500)


class StockResultSerializer(serializers.Serializer):
    reference = serializers.UUIDField()
    subject_id = serializers.CharField(required=False)
    code = serializers.CharField()
    state = serializers.ChoiceField(choices=RevisedPalletState.choices)
    revision = serializers.CharField()


class QueueQuerySerializer(serializers.Serializer):
    queue = serializers.ChoiceField(choices=list(QUEUES))


class QueueLineSerializer(StockLineSerializer):
    line_id = serializers.CharField()


class QueuePalletSerializer(serializers.Serializer):
    code = serializers.CharField()
    state = serializers.ChoiceField(choices=RevisedPalletState.choices)
    revision = serializers.CharField()
    category_code = serializers.CharField(allow_null=True)
    receipt_reference = serializers.CharField()
    shipment_reference = serializers.CharField(allow_null=True)
    lines = QueueLineSerializer(many=True)


class DockQueueView(WarehouseModeView, APIView):
    warehouse_mode = WarehouseMode.REVISED

    @extend_schema(
        parameters=[QueueQuerySerializer],
        responses={200: QueuePalletSerializer(many=True), **ERRORS},
    )
    def get(self, request):
        query = QueueQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        queue = query.validated_data["queue"]
        if queue == "draft" and not request.user.has_capability(Capability.OPERATE_STOCK):
            raise PermissionDenied("Only stock operators can inspect draft paperwork.")
        return Response(QueuePalletSerializer(dock_queue(QUEUES[queue]), many=True).data)


class StockCommandView(WarehouseModeView, APIView):
    warehouse_mode = WarehouseMode.REVISED
    required_capability = Capability.OPERATE_STOCK
    operation_class = None
    serializer_class = None

    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data.copy()
        key = data.pop("request_key")
        outcome = execute_stock_operation(
            self.operation_class(**data),
            actor=request.user,
            request_key=key,
            session=request.auth,
        )
        return Response(outcome.payload, status=outcome.status_code)


@extend_schema(request=RegisterDraftSerializer, responses={200: StockResultSerializer, **ERRORS})
class RegisterDraftView(StockCommandView):
    operation_class = RegisterDraft
    serializer_class = RegisterDraftSerializer


@extend_schema(request=EditDraftLineSerializer, responses={200: StockResultSerializer, **ERRORS})
class EditDraftLineView(StockCommandView):
    operation_class = EditDraftLine
    serializer_class = EditDraftLineSerializer


@extend_schema(request=ReceiveSerializer, responses={200: StockResultSerializer, **ERRORS})
class ReceiveView(StockCommandView):
    operation_class = ReceiveOperation
    serializer_class = ReceiveSerializer


@extend_schema(request=VoidDraftSerializer, responses={200: StockResultSerializer, **ERRORS})
class VoidDraftView(StockCommandView):
    operation_class = VoidDraft
    serializer_class = VoidDraftSerializer


urlpatterns = [
    path("queues/", DockQueueView.as_view()),
    path("drafts/", transaction.non_atomic_requests(RegisterDraftView.as_view())),
    path("draft-lines/", transaction.non_atomic_requests(EditDraftLineView.as_view())),
    path("receive/", transaction.non_atomic_requests(ReceiveView.as_view())),
    path("void/", transaction.non_atomic_requests(VoidDraftView.as_view())),
]

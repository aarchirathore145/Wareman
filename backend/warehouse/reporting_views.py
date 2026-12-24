"""Authenticated dashboard and CSV contracts for the revised warehouse."""

from django.db import transaction
from django.urls import path
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import serializers
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.roles import Capability
from warehouse.history_views import HistoryDates, MovementHistorySerializer
from warehouse.mode import WarehouseMode
from warehouse.mode_views import WarehouseModeView
from warehouse.models import RevisedMovementAction, RevisedPalletState
from warehouse.receiving_views import ERRORS
from warehouse.reporting_csv import report_csv
from warehouse.reporting_selectors import (
    ReportPeriod,
    dashboard_snapshot,
    inventory_rows,
    period_movements,
    report_snapshot,
)
from warehouse.revised_views import WarehouseSnapshotSerializer


class MovementReportFilter(HistoryDates):
    location = serializers.CharField(max_length=2, required=False)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs.get("start") is not None and attrs.get("end") is None:
            raise serializers.ValidationError("Supply the end date with a start date.")
        if location := attrs.get("location"):
            attrs["location"] = location.upper()
        return attrs


class DashboardFilter(MovementReportFilter):
    search = serializers.CharField(max_length=64, required=False)


class InventoryReportFilter(serializers.Serializer):
    search = serializers.CharField(max_length=64, required=False)


class InventoryTotalsSerializer(serializers.Serializer):
    units = serializers.CharField()
    rack_units = serializers.CharField()
    dock_units = serializers.CharField()
    pallet_count = serializers.IntegerField()


class ReportProductSerializer(InventoryTotalsSerializer):
    sku = serializers.CharField()
    product_name = serializers.CharField()


class ReportLotSerializer(ReportProductSerializer):
    lot_code = serializers.CharField()
    expiry_date = serializers.DateField(allow_null=True)


class ReportInventorySerializer(serializers.Serializer):
    total = InventoryTotalsSerializer()
    products = ReportProductSerializer(many=True)
    lots = ReportLotSerializer(many=True)


class ReportPeriodSerializer(serializers.Serializer):
    start = serializers.DateField()
    end = serializers.DateField()
    location = serializers.CharField(allow_blank=True)


class MovementTrendSerializer(serializers.Serializer):
    day = serializers.DateField()
    action = serializers.ChoiceField(choices=RevisedMovementAction.choices)
    count = serializers.IntegerField()


class RejectionCountSerializer(serializers.Serializer):
    reason_code = serializers.CharField()
    count = serializers.IntegerField()


class DashboardSerializer(serializers.Serializer):
    snapshot_at = serializers.DateTimeField()
    map = WarehouseSnapshotSerializer()
    inventory = ReportInventorySerializer()
    period = ReportPeriodSerializer()
    trends = MovementTrendSerializer(many=True)
    recent = MovementHistorySerializer(many=True)
    rejections = RejectionCountSerializer(many=True)


class ReportView(WarehouseModeView, APIView):
    warehouse_mode = WarehouseMode.REVISED
    required_capability = Capability.VIEW_DASHBOARD

    def filters(self, request):
        params = self.filter_serializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        return params.validated_data


class DashboardView(ReportView):
    filter_serializer = DashboardFilter

    @extend_schema(parameters=[DashboardFilter], responses={200: DashboardSerializer, **ERRORS})
    def get(self, request):
        data = self.filters(request)
        with report_snapshot() as captured_at:
            payload = DashboardSerializer(dashboard_snapshot(request.user, data, captured_at)).data
        return Response(payload, headers={"Cache-Control": "private, no-store"})


CSV_RESPONSES = {
    (200, "text/csv"): OpenApiResponse(response=OpenApiTypes.BINARY, description="CSV report"),
    **{(status, "application/json"): schema for status, schema in ERRORS.items()},
}


class CSVErrorRenderer(JSONRenderer):
    media_type = "text/csv"
    format = "csv"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        # Successful downloads are HttpResponses. DRF still renders errors as structured JSON.
        renderer_context["response"]["Content-Type"] = "application/json"
        return super().render(data, accepted_media_type, renderer_context)


class CSVReportView(ReportView):
    renderer_classes = [JSONRenderer, CSVErrorRenderer]


class InventoryCSVView(CSVReportView):
    filter_serializer = InventoryReportFilter

    @extend_schema(parameters=[InventoryReportFilter], responses=CSV_RESPONSES)
    def get(self, request):
        search = self.filters(request).get("search", "")
        with report_snapshot() as captured_at:
            records = [
                (
                    line.pallet.code,
                    line.lot.product.sku,
                    line.lot.lot_code,
                    str(line.lot.expiry_date or ""),
                    line.pallet.state,
                    "rack" if line.pallet.state == RevisedPalletState.STORED else "dock",
                    line.units,
                )
                for line in inventory_rows(search).iterator(chunk_size=1000)
            ]
        return report_csv(
            "wareman-inventory.csv",
            {
                "generated_at": timezone.now().isoformat(),
                "snapshot_at": captured_at.isoformat(),
                "search": search,
            },
            ("pallet", "sku", "lot", "expiry_date", "state", "position", "units"),
            records,
        )


class MovementCSVView(CSVReportView):
    filter_serializer = MovementReportFilter

    @extend_schema(parameters=[MovementReportFilter], responses=CSV_RESPONSES)
    def get(self, request):
        data = self.filters(request)
        with report_snapshot() as captured_at:
            period = ReportPeriod.from_filters(data, captured_at)
            records = MovementHistorySerializer(
                period_movements(period).order_by("occurred_at", "pk"), many=True
            ).data
        keys = (
            "id",
            "code",
            "action",
            "occurred_at",
            "actor_id",
            "actor",
            "source",
            "destination",
            "receipt_reference",
            "shipment_reference",
        )
        return report_csv(
            "wareman-movements.csv",
            {
                "generated_at": timezone.now().isoformat(),
                "start": period.start,
                "end": period.end,
                "location": period.location,
            },
            keys,
            ([record[key] for key in keys] for record in records),
        )


urlpatterns = [
    path("dashboard/", transaction.non_atomic_requests(DashboardView.as_view())),
    path("inventory.csv", transaction.non_atomic_requests(InventoryCSVView.as_view())),
    path("movements.csv", transaction.non_atomic_requests(MovementCSVView.as_view())),
]

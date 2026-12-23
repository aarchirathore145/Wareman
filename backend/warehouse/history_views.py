"""Scoped movement and audit read-only HTTP contracts."""

from datetime import date

from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.generics import GenericAPIView
from rest_framework.pagination import CursorPagination
from rest_framework.response import Response

from accounts.roles import Capability
from warehouse.history_selectors import (
    adjustment_trace,
    audit_events,
    count_trace,
    local_date_window,
    movements,
    pallet_timeline,
)
from warehouse.mode import WarehouseMode
from warehouse.mode_views import WarehouseModeView
from warehouse.models import Adjustment, AuditOutcome, RevisedMovementAction, StockCount
from warehouse.receiving_views import ERRORS


class HistoryDates(serializers.Serializer):
    start = serializers.DateField(required=False)
    end = serializers.DateField(required=False)

    def validate(self, attrs):
        start, end = attrs.get("start"), attrs.get("end")
        if start and end and start > end:
            raise serializers.ValidationError("Start date must be on or before end date.")
        if any(value in (date.min, date.max) for value in (start, end)):
            raise serializers.ValidationError(
                "Choose dates within the supported warehouse calendar."
            )
        return attrs


class TimelineFilter(serializers.Serializer):
    code = serializers.CharField(max_length=32)


class MovementFilter(HistoryDates):
    code = serializers.CharField(max_length=32, required=False)
    action = serializers.ChoiceField(choices=RevisedMovementAction.choices, required=False)
    location = serializers.CharField(max_length=2, required=False)
    actor = serializers.IntegerField(min_value=1, max_value=(1 << 63) - 1, required=False)


class AuditFilter(HistoryDates):
    actor = serializers.IntegerField(min_value=1, max_value=(1 << 63) - 1, required=False)
    entity = serializers.CharField(max_length=32, required=False)
    subject = serializers.IntegerField(min_value=0, max_value=(1 << 63) - 1, required=False)
    action = serializers.CharField(max_length=64, required=False)
    outcome = serializers.ChoiceField(choices=AuditOutcome.choices, required=False)
    reference = serializers.UUIDField(required=False)


class MovementHistorySerializer(serializers.Serializer):
    id = serializers.CharField()
    code = serializers.CharField(source="pallet.code")
    actor_id = serializers.CharField()
    actor = serializers.CharField(source="actor.username")
    occurred_at = serializers.DateTimeField()
    action = serializers.ChoiceField(choices=RevisedMovementAction.choices)
    source = serializers.CharField(source="source.code", allow_null=True)
    destination = serializers.CharField(source="destination.code", allow_null=True)
    receipt_reference = serializers.CharField(source="receipt.reference", allow_null=True)
    shipment_reference = serializers.CharField(source="shipment.reference", allow_null=True)


AUDIT_FIELDS = {
    "account": {"role", "is_active", "first_name", "last_name"},
    "product": {"sku", "display_name", "category_code", "tracks_expiry", "is_active"},
    "location": {"is_blocked", "maintenance_reason"},
    "zone": {"allowed_categories", "occupied_slot_cap"},
    "revisedpallet": {
        "state",
        "receipt_id",
        "shipment_id",
        "category_code",
        "location",
        "revision",
        "line_id",
        "lot_id",
        "units",
        "reason",
        "display_description",
        "handling_notes",
    },
    "stockcount": {"status", "pallet_revision"},
    "adjustment": {"status", "reason", "count_id", "pallet_revision"},
}


class AuditEventSerializer(serializers.Serializer):
    id = serializers.CharField()
    actor_id = serializers.CharField()
    actor = serializers.CharField(source="actor.username")
    recorded_at = serializers.DateTimeField()
    action = serializers.CharField()
    subject_type = serializers.CharField()
    subject_id = serializers.CharField()
    outcome = serializers.ChoiceField(choices=AuditOutcome.choices)
    reference = serializers.UUIDField(source="public_reference", allow_null=True)
    reason_code = serializers.CharField()
    reason = serializers.CharField()
    before = serializers.SerializerMethodField()
    after = serializers.SerializerMethodField()

    def get_before(self, event) -> dict | None:
        return self._safe_values(event.subject_type, event.before)

    def get_after(self, event) -> dict | None:
        return self._safe_values(event.subject_type, event.after)

    @staticmethod
    def _safe_values(subject_type, values):
        if not isinstance(values, dict):
            return None
        keys = AUDIT_FIELDS.get(subject_type, ())
        return {
            key: value
            for key, value in values.items()
            if key in keys
            and (
                value is None
                or isinstance(value, (str, int, bool))
                or (
                    key == "allowed_categories"
                    and isinstance(value, list)
                    and all(isinstance(item, str) for item in value)
                )
            )
        }


class HistoryList(WarehouseModeView, GenericAPIView):
    warehouse_mode = WarehouseMode.REVISED

    def respond(self, queryset):
        return self.get_paginated_response(
            self.get_serializer(self.paginate_queryset(queryset), many=True).data
        )


class TimelineEventSerializer(MovementHistorySerializer):
    pass


class TimelinePagination(CursorPagination):
    # The extra row used for the next link comes from the same statement as the page.
    ordering = ("occurred_at", "pk")
    page_size = 25


class TimelineView(HistoryList):
    serializer_class = TimelineEventSerializer
    pagination_class = TimelinePagination

    @extend_schema(
        parameters=[TimelineFilter], responses={200: TimelineEventSerializer(many=True), **ERRORS}
    )
    def get(self, request):
        params = TimelineFilter(data=request.query_params)
        params.is_valid(raise_exception=True)
        return self.respond(pallet_timeline(request.user, params.validated_data["code"]))


class MovementView(HistoryList):
    required_capability = Capability.VIEW_WAREHOUSE_HISTORY
    serializer_class = MovementHistorySerializer

    @extend_schema(
        parameters=[MovementFilter], responses={200: MovementHistorySerializer(many=True), **ERRORS}
    )
    def get(self, request):
        params = MovementFilter(data=request.query_params)
        params.is_valid(raise_exception=True)
        filters = params.validated_data
        rows = local_date_window(
            movements(), "occurred_at", filters.get("start"), filters.get("end")
        )
        for key, field in (("code", "pallet__code"), ("actor", "actor_id"), ("action", "action")):
            if key in filters:
                rows = rows.filter(**{field: filters[key]})
        if location := filters.get("location"):
            rows = rows.filter(
                Q(source__code=location.upper()) | Q(destination__code=location.upper())
            )
        return self.respond(rows.order_by("-occurred_at", "-pk"))


class MovementDetailView(MovementView):
    @extend_schema(responses={200: MovementHistorySerializer, **ERRORS})
    def get(self, request, entry_id: int):
        return Response(self.get_serializer(get_object_or_404(movements(), pk=entry_id)).data)


class AuditView(HistoryList):
    required_capability = Capability.VIEW_WAREHOUSE_HISTORY
    serializer_class = AuditEventSerializer

    @extend_schema(
        parameters=[AuditFilter], responses={200: AuditEventSerializer(many=True), **ERRORS}
    )
    def get(self, request):
        params = AuditFilter(data=request.query_params)
        params.is_valid(raise_exception=True)
        filters = params.validated_data
        rows = local_date_window(
            audit_events(), "recorded_at", filters.get("start"), filters.get("end")
        )
        fields = {
            "actor": "actor_id",
            "entity": "subject_type",
            "subject": "subject_id",
            "action": "action",
            "outcome": "outcome",
            "reference": "public_reference",
        }
        return self.respond(
            rows.filter(
                **{fields[key]: value for key, value in filters.items() if key in fields}
            ).order_by("-recorded_at", "-pk")
        )


class AuditDetailView(AuditView):
    @extend_schema(responses={200: AuditEventSerializer, **ERRORS})
    def get(self, request, entry_id: int):
        return Response(self.get_serializer(get_object_or_404(audit_events(), pk=entry_id)).data)


class CountTraceView(AuditView):
    @extend_schema(responses={200: AuditEventSerializer(many=True), **ERRORS})
    def get(self, request, entry_id: int):
        get_object_or_404(StockCount, pk=entry_id)
        return self.respond(count_trace(entry_id))


class AdjustmentTraceView(AuditView):
    @extend_schema(responses={200: AuditEventSerializer(many=True), **ERRORS})
    def get(self, request, entry_id: int):
        get_object_or_404(Adjustment, pk=entry_id)
        return self.respond(adjustment_trace(entry_id))


urlpatterns = [
    path("pallet/", TimelineView.as_view()),
    path("movements/", MovementView.as_view()),
    path("movements/<int:entry_id>/", MovementDetailView.as_view()),
    path("audit/", AuditView.as_view()),
    path("audit/<int:entry_id>/", AuditDetailView.as_view()),
    path("audit/counts/<int:entry_id>/", CountTraceView.as_view()),
    path("audit/adjustments/<int:entry_id>/", AdjustmentTraceView.as_view()),
]

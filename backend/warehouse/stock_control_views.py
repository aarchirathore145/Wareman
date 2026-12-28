"""Stock control transport and read projections."""

from datetime import timedelta

from django.db import transaction
from django.db.models import Prefetch
from django.urls import path
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.generics import GenericAPIView

from accounts.roles import Capability
from warehouse.calendar import UPCOMING_EXPIRY_DAYS, warehouse_date
from warehouse.mode import WarehouseMode
from warehouse.mode_views import WarehouseModeView
from warehouse.models import (
    ON_HAND_PALLET_STATES,
    Adjustment,
    AdjustmentLine,
    AdjustmentStatus,
    CountLine,
    CountStatus,
    Lot,
    PalletLine,
    StockCount,
)
from warehouse.receiving_views import (
    ERRORS,
    BigIntegerText,
    PalletCommandSerializer,
    StockCommandView,
    StockResultSerializer,
    StrictCatalogWrite,
)
from warehouse.stock_control import (
    ApproveAdjustment,
    LotQuantity,
    OpenCount,
    RejectAdjustment,
    RequestAdjustment,
    SubmitCount,
)


class CountLineInput(StrictCatalogWrite):
    lot_id = BigIntegerText(minimum=1)
    units = BigIntegerText()


class DeltaLineInput(StrictCatalogWrite):
    lot_id = BigIntegerText(minimum=1)
    units = BigIntegerText(minimum=-(1 << 63))


class SubmitCountInput(StrictCatalogWrite):
    request_key = serializers.UUIDField()
    code = serializers.CharField(max_length=32)
    count_id = BigIntegerText(minimum=1)
    lines = CountLineInput(many=True, allow_empty=False)

    def validate_lines(self, lines):
        return tuple(LotQuantity(**line) for line in lines)


class RequestAdjustmentInput(PalletCommandSerializer):
    reason = serializers.CharField(max_length=500)
    count_id = BigIntegerText(minimum=1, required=False)
    lines = DeltaLineInput(many=True, allow_empty=False)

    def validate_lines(self, lines):
        return tuple(LotQuantity(**line) for line in lines)


class ReviewAdjustmentInput(StrictCatalogWrite):
    request_key = serializers.UUIDField()
    code = serializers.CharField(max_length=32)
    adjustment_id = BigIntegerText(minimum=1)


class RejectAdjustmentInput(ReviewAdjustmentInput):
    reason = serializers.CharField(max_length=500)


@extend_schema(request=PalletCommandSerializer, responses={200: StockResultSerializer, **ERRORS})
class OpenCountView(StockCommandView):
    operation_class = OpenCount
    serializer_class = PalletCommandSerializer


@extend_schema(request=SubmitCountInput, responses={200: StockResultSerializer, **ERRORS})
class SubmitCountView(StockCommandView):
    operation_class = SubmitCount
    serializer_class = SubmitCountInput


@extend_schema(request=RequestAdjustmentInput, responses={200: StockResultSerializer, **ERRORS})
class RequestAdjustmentView(StockCommandView):
    operation_class = RequestAdjustment
    serializer_class = RequestAdjustmentInput


@extend_schema(request=ReviewAdjustmentInput, responses={200: StockResultSerializer, **ERRORS})
class ApproveAdjustmentView(StockCommandView):
    required_capability = Capability.REVIEW_ADJUSTMENTS
    operation_class = ApproveAdjustment
    serializer_class = ReviewAdjustmentInput


@extend_schema(request=RejectAdjustmentInput, responses={200: StockResultSerializer, **ERRORS})
class RejectAdjustmentView(StockCommandView):
    required_capability = Capability.REVIEW_ADJUSTMENTS
    operation_class = RejectAdjustment
    serializer_class = RejectAdjustmentInput


class LotIdentitySerializer(serializers.Serializer):
    lot_id = serializers.CharField(source="lot.id")
    sku = serializers.CharField(source="lot.product.sku")
    lot_code = serializers.CharField(source="lot.lot_code")


class ObservedLineSerializer(LotIdentitySerializer):
    expected_units = serializers.CharField()
    observed_units = serializers.CharField(allow_null=True)
    variance = serializers.SerializerMethodField()

    def get_variance(self, line) -> str | None:
        if line.observed_units is None:
            return None
        return str(line.observed_units - line.expected_units)


class StockCountSerializer(serializers.Serializer):
    id = serializers.CharField()
    code = serializers.CharField(source="pallet.code")
    pallet_revision = serializers.CharField()
    status = serializers.ChoiceField(choices=CountStatus.choices)
    opened_by = serializers.CharField(source="opened_by.username")
    opened_at = serializers.DateTimeField()
    submitted_by = serializers.CharField(source="submitted_by.username", allow_null=True)
    submitted_at = serializers.DateTimeField(allow_null=True)
    lines = ObservedLineSerializer(many=True)


class AdjustmentLineSerializer(LotIdentitySerializer):
    units_delta = serializers.CharField()


class AdjustmentSerializer(serializers.Serializer):
    id = serializers.CharField()
    code = serializers.CharField(source="pallet.code")
    count_id = serializers.CharField(allow_null=True)
    expected_revision = serializers.CharField()
    status = serializers.ChoiceField(choices=AdjustmentStatus.choices)
    request_reason = serializers.CharField()
    requester = serializers.CharField(source="requester.username")
    requester_id = serializers.CharField()
    requested_at = serializers.DateTimeField()
    reviewer = serializers.CharField(source="reviewer.username", allow_null=True)
    reviewed_at = serializers.DateTimeField(allow_null=True)
    review_reason = serializers.CharField()
    lines = AdjustmentLineSerializer(many=True)


class ExpiryAlertSerializer(LotIdentitySerializer):
    code = serializers.CharField(source="pallet.code")
    units = serializers.CharField()
    expiry_date = serializers.DateField(source="lot.expiry_date")
    status = serializers.SerializerMethodField()

    def get_status(self, line) -> str:
        return "expired" if line.lot.expiry_date < self.context["today"] else "upcoming"


class LotLookupSerializer(serializers.Serializer):
    id = serializers.CharField()
    sku = serializers.CharField(source="product.sku")
    lot_code = serializers.CharField()


class PalletFilter(serializers.Serializer):
    code = serializers.CharField(max_length=32, required=False)


class LotFilter(serializers.Serializer):
    sku = serializers.CharField(max_length=64)


class StockControlList(WarehouseModeView, GenericAPIView):
    warehouse_mode = WarehouseMode.REVISED

    def respond(self, queryset, **context):
        page = self.paginate_queryset(queryset)
        serializer = self.get_serializer(page, many=True, context=context)
        return self.get_paginated_response(serializer.data)


class StockCountList(StockControlList):
    serializer_class = StockCountSerializer

    @extend_schema(
        parameters=[PalletFilter], responses={200: StockCountSerializer(many=True), **ERRORS}
    )
    def get(self, request):
        params = PalletFilter(data=request.query_params)
        params.is_valid(raise_exception=True)
        qs = (
            StockCount.objects.select_related("pallet", "opened_by", "submitted_by")
            .prefetch_related(
                Prefetch(
                    "lines",
                    queryset=CountLine.objects.select_related("lot__product").order_by("lot_id"),
                )
            )
            .order_by("-opened_at", "-pk")
        )
        if not request.user.has_capability(Capability.OPERATE_STOCK):
            qs = qs.filter(status=CountStatus.SUBMITTED)
        if code := params.validated_data.get("code"):
            qs = qs.filter(pallet__code=code)
        return self.respond(qs)


class AdjustmentList(StockControlList):
    serializer_class = AdjustmentSerializer
    required_capability = Capability.OPERATE_STOCK

    @extend_schema(
        parameters=[PalletFilter], responses={200: AdjustmentSerializer(many=True), **ERRORS}
    )
    def get(self, request):
        params = PalletFilter(data=request.query_params)
        params.is_valid(raise_exception=True)
        qs = (
            Adjustment.objects.select_related("pallet", "requester", "reviewer")
            .prefetch_related(
                Prefetch(
                    "lines",
                    queryset=AdjustmentLine.objects.select_related("lot__product").order_by(
                        "lot_id"
                    ),
                )
            )
            .order_by("-requested_at", "-pk")
        )
        if not request.user.has_capability(Capability.REVIEW_ADJUSTMENTS):
            qs = qs.filter(requester=request.user)
        if code := params.validated_data.get("code"):
            qs = qs.filter(pallet__code=code)
        return self.respond(qs)


class ExpiryList(StockControlList):
    serializer_class = ExpiryAlertSerializer

    @extend_schema(responses={200: ExpiryAlertSerializer(many=True), **ERRORS})
    def get(self, request):
        today = warehouse_date(timezone.now())
        qs = (
            PalletLine.objects.select_related("lot__product", "pallet")
            .filter(
                pallet__state__in=ON_HAND_PALLET_STATES,
                units__gt=0,
                lot__expiry_date__lte=today + timedelta(days=UPCOMING_EXPIRY_DAYS),
            )
            .order_by("lot__expiry_date", "pallet__code", "lot_id")
        )
        return self.respond(qs, today=today)


class LotLookup(StockControlList):
    serializer_class = LotLookupSerializer
    required_capability = Capability.OPERATE_STOCK

    @extend_schema(
        parameters=[LotFilter], responses={200: LotLookupSerializer(many=True), **ERRORS}
    )
    def get(self, request):
        params = LotFilter(data=request.query_params)
        params.is_valid(raise_exception=True)
        return self.respond(
            Lot.objects.select_related("product")
            .filter(
                product__sku=params.validated_data["sku"],
            )
            .order_by("lot_code", "pk")
        )


urlpatterns = [
    path("counts/", StockCountList.as_view()),
    path("adjustments/", AdjustmentList.as_view()),
    path("expiry/", ExpiryList.as_view()),
    path("lots/", LotLookup.as_view()),
    path("open-count/", transaction.non_atomic_requests(OpenCountView.as_view())),
    path("submit-count/", transaction.non_atomic_requests(SubmitCountView.as_view())),
    path("request-adjustment/", transaction.non_atomic_requests(RequestAdjustmentView.as_view())),
    path("approve-adjustment/", transaction.non_atomic_requests(ApproveAdjustmentView.as_view())),
    path("reject-adjustment/", transaction.non_atomic_requests(RejectAdjustmentView.as_view())),
]

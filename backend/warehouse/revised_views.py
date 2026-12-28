"""HTTP contracts for the revised floor plan and configuration commands."""

from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.roles import Capability
from accounts.serializers import ApiErrorSerializer
from warehouse import layout_services, revised_selectors
from warehouse.mode import WarehouseMode, warehouse_mode
from warehouse.mode_views import WarehouseModeView
from warehouse.models import LocationKind


class WarehouseModeSerializer(serializers.Serializer):
    mode = serializers.ChoiceField(choices=WarehouseMode.choices)


class ActiveWarehouseModeView(APIView):
    @extend_schema(responses={200: WarehouseModeSerializer, 401: ApiErrorSerializer})
    def get(self, request):
        return Response({"mode": warehouse_mode()})


class PalletSummarySerializer(serializers.Serializer):
    code = serializers.CharField()
    category_code = serializers.CharField()
    description = serializers.CharField()
    revision = serializers.CharField()


class ZoneSummarySerializer(serializers.Serializer):
    code = serializers.CharField()
    allowed_categories = serializers.ListField(child=serializers.CharField())
    occupied_slot_cap = serializers.IntegerField()
    occupied = serializers.IntegerField()
    racks = serializers.IntegerField()


class MapCellSerializer(serializers.Serializer):
    code = serializers.CharField()
    kind = serializers.ChoiceField(choices=LocationKind.choices)
    status = serializers.ChoiceField(choices=revised_selectors.CellStatus.choices)
    zone = ZoneSummarySerializer(allow_null=True)
    pallet = PalletSummarySerializer(allow_null=True)
    maintenance_reason = serializers.CharField()


class CapacitySerializer(serializers.Serializer):
    racks = serializers.IntegerField()
    occupied = serializers.IntegerField()
    free = serializers.IntegerField()
    blocked = serializers.IntegerField()
    usable = serializers.IntegerField()
    utilization = serializers.FloatField(allow_null=True)


class WarehouseSnapshotSerializer(serializers.Serializer):
    cells = MapCellSerializer(many=True)
    capacity = CapacitySerializer()
    eligible_racks = serializers.ListField(child=serializers.CharField(), allow_null=True)


class WarehouseMapQuerySerializer(serializers.Serializer):
    pallet = serializers.CharField(required=False, max_length=32)


class PlacementPalletSerializer(serializers.Serializer):
    code = serializers.CharField()
    category_code = serializers.CharField()
    revision = serializers.CharField()


class MaintenanceReasonSerializer(serializers.Serializer):
    reason = serializers.CharField()


class ZonePolicySerializer(serializers.Serializer):
    occupied_slot_cap = serializers.IntegerField(min_value=0, required=False)
    allowed_categories = serializers.ListField(
        child=serializers.CharField(max_length=32), required=False
    )

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Provide a cap or allowed category codes.")
        return attrs


class RevisedWarehouseView(WarehouseModeView, APIView):
    warehouse_mode = WarehouseMode.REVISED


WRITE_RESPONSES = {
    204: None,
    400: ApiErrorSerializer,
    401: ApiErrorSerializer,
    403: ApiErrorSerializer,
    404: ApiErrorSerializer,
    409: ApiErrorSerializer,
}


class WarehouseSnapshotView(RevisedWarehouseView):
    @extend_schema(
        parameters=[WarehouseMapQuerySerializer],
        responses={
            200: WarehouseSnapshotSerializer,
            400: ApiErrorSerializer,
            401: ApiErrorSerializer,
            403: ApiErrorSerializer,
            404: ApiErrorSerializer,
            409: ApiErrorSerializer,
        },
    )
    def get(self, request):
        query = WarehouseMapQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        pallet = query.validated_data.get("pallet")
        snapshot = revised_selectors.warehouse_snapshot(request.user, selected_code=pallet)
        return Response(WarehouseSnapshotSerializer(snapshot).data)


class RevisedLocationView(RevisedWarehouseView):
    @extend_schema(
        responses={
            200: MapCellSerializer,
            401: ApiErrorSerializer,
            403: ApiErrorSerializer,
            404: ApiErrorSerializer,
            409: ApiErrorSerializer,
        }
    )
    def get(self, request, code: str):
        cells = revised_selectors.warehouse_snapshot(request.user).cells
        cell = next((cell for cell in cells if cell.code == code.upper()), None)
        if cell is None:
            raise NotFound("The location was not found.")
        return Response(MapCellSerializer(cell).data)


class PlacementPalletsView(RevisedWarehouseView):
    required_capability = Capability.OPERATE_STOCK

    @extend_schema(
        responses={
            200: PlacementPalletSerializer(many=True),
            401: ApiErrorSerializer,
            403: ApiErrorSerializer,
            404: ApiErrorSerializer,
        }
    )
    def get(self, request):
        pallets = revised_selectors.placement_pallets(request.user)
        return Response(PlacementPalletSerializer(pallets, many=True).data)


class BlockRackView(RevisedWarehouseView):
    required_capability = Capability.MANAGE_WAREHOUSE

    @extend_schema(request=MaintenanceReasonSerializer, responses=WRITE_RESPONSES)
    def post(self, request, code: str):
        payload = MaintenanceReasonSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        layout_services.block_rack(request.user, code=code.upper(), **payload.validated_data)
        return Response(status=status.HTTP_204_NO_CONTENT)


class ReopenRackView(RevisedWarehouseView):
    required_capability = Capability.MANAGE_WAREHOUSE

    @extend_schema(request=None, responses=WRITE_RESPONSES)
    def post(self, request, code: str):
        layout_services.reopen_rack(request.user, code=code.upper())
        return Response(status=status.HTTP_204_NO_CONTENT)


class ZonePolicyView(RevisedWarehouseView):
    required_capability = Capability.MANAGE_WAREHOUSE

    @extend_schema(request=ZonePolicySerializer, responses=WRITE_RESPONSES)
    def patch(self, request, code: str):
        payload = ZonePolicySerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        layout_services.update_zone(request.user, code=code, **payload.validated_data)
        return Response(status=status.HTTP_204_NO_CONTENT)


urlpatterns = [
    path("mode/", ActiveWarehouseModeView.as_view()),
    path("map/", WarehouseSnapshotView.as_view()),
    path("location/<str:code>/", RevisedLocationView.as_view()),
    path("location/<str:code>/block/", BlockRackView.as_view()),
    path("location/<str:code>/reopen/", ReopenRackView.as_view()),
    path("placement-pallets/", PlacementPalletsView.as_view()),
    path("zones/<str:code>/", ZonePolicyView.as_view()),
]

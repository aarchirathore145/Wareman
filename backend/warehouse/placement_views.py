"""HTTP contracts for revised placement and outbound stock commands."""

from django.db import transaction
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers

from warehouse.placement import (
    DispatchOperation,
    LoadOperation,
    ReturnOperation,
    TransferOperation,
    UnloadOperation,
)
from warehouse.receiving_views import (
    ERRORS,
    PalletCommandSerializer,
    StockCommandView,
    StockResultSerializer,
)


class LoadSerializer(PalletCommandSerializer):
    destination = serializers.CharField(max_length=2)


class TransferSerializer(LoadSerializer):
    source = serializers.CharField(max_length=2)


class UnloadSerializer(PalletCommandSerializer):
    source = serializers.CharField(max_length=2)
    shipment_reference = serializers.CharField(max_length=64)


class ReturnSerializer(LoadSerializer):
    reason = serializers.CharField(max_length=500)


class DispatchSerializer(PalletCommandSerializer):
    shipment_reference = serializers.CharField(max_length=64)


@extend_schema(request=LoadSerializer, responses={200: StockResultSerializer, **ERRORS})
class LoadView(StockCommandView):
    operation_class = LoadOperation
    serializer_class = LoadSerializer


@extend_schema(request=TransferSerializer, responses={200: StockResultSerializer, **ERRORS})
class TransferView(StockCommandView):
    operation_class = TransferOperation
    serializer_class = TransferSerializer


@extend_schema(request=UnloadSerializer, responses={200: StockResultSerializer, **ERRORS})
class UnloadView(StockCommandView):
    operation_class = UnloadOperation
    serializer_class = UnloadSerializer


@extend_schema(request=ReturnSerializer, responses={200: StockResultSerializer, **ERRORS})
class ReturnView(StockCommandView):
    operation_class = ReturnOperation
    serializer_class = ReturnSerializer


@extend_schema(request=DispatchSerializer, responses={200: StockResultSerializer, **ERRORS})
class DispatchView(StockCommandView):
    operation_class = DispatchOperation
    serializer_class = DispatchSerializer


urlpatterns = [
    path("load/", transaction.non_atomic_requests(LoadView.as_view())),
    path("transfer/", transaction.non_atomic_requests(TransferView.as_view())),
    path("unload/", transaction.non_atomic_requests(UnloadView.as_view())),
    path("return/", transaction.non_atomic_requests(ReturnView.as_view())),
    path("dispatch/", transaction.non_atomic_requests(DispatchView.as_view())),
]

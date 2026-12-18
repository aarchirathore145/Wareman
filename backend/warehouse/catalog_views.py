from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.roles import Capability
from accounts.serializers import ApiErrorSerializer
from warehouse import catalog_selectors, catalog_services
from warehouse.catalog_serializers import (
    CatalogPalletDetailSerializer,
    CreateProductSerializer,
    PalletCodeSerializer,
    ProductSerializer,
    StockSearchQuerySerializer,
    StockSearchResultSerializer,
    UpdatePalletMetadataSerializer,
    UpdateProductSerializer,
)
from warehouse.mode import WarehouseMode
from warehouse.mode_views import WarehouseModeView
from warehouse.models import Product

ERRORS = {code: ApiErrorSerializer for code in (400, 401, 403, 404, 409)}


class ProductListView(WarehouseModeView, GenericAPIView):
    warehouse_mode = WarehouseMode.REVISED
    serializer_class = ProductSerializer
    required_capabilities = {"post": Capability.MANAGE_CATALOG}

    @extend_schema(responses={200: ProductSerializer(many=True), **ERRORS})
    def get(self, request):
        products = self.paginate_queryset(Product.objects.order_by("sku"))
        return self.get_paginated_response(self.get_serializer(products, many=True).data)

    @extend_schema(request=CreateProductSerializer, responses={201: ProductSerializer, **ERRORS})
    def post(self, request):
        payload = CreateProductSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        product = catalog_services.create_product(request.user, **payload.validated_data)
        return Response(self.get_serializer(product).data, status=status.HTTP_201_CREATED)


class ProductUpdateView(WarehouseModeView, APIView):
    warehouse_mode = WarehouseMode.REVISED
    required_capability = Capability.MANAGE_CATALOG

    @extend_schema(request=UpdateProductSerializer, responses={200: ProductSerializer, **ERRORS})
    def patch(self, request, product_id: int):
        payload = UpdateProductSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        product = catalog_services.update_product(
            request.user, product_id=product_id, **payload.validated_data
        )
        return Response(ProductSerializer(product).data)


class StockSearchView(WarehouseModeView, GenericAPIView):
    warehouse_mode = WarehouseMode.REVISED
    serializer_class = StockSearchResultSerializer

    @extend_schema(
        parameters=[StockSearchQuerySerializer],
        responses={200: StockSearchResultSerializer(many=True), **ERRORS},
    )
    def get(self, request):
        query = StockSearchQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        rows = self.paginate_queryset(catalog_selectors.search_stock(query.validated_data["q"]))
        return self.get_paginated_response(self.get_serializer(rows, many=True).data)


class CatalogPalletView(WarehouseModeView, APIView):
    warehouse_mode = WarehouseMode.REVISED
    required_capabilities = {"patch": Capability.MANAGE_CATALOG}

    def _code(self, request):
        query = PalletCodeSerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        return query.validated_data["code"]

    @extend_schema(
        parameters=[PalletCodeSerializer], responses={200: CatalogPalletDetailSerializer, **ERRORS}
    )
    def get(self, request):
        return Response(
            CatalogPalletDetailSerializer(
                catalog_selectors.pallet_contents(self._code(request))
            ).data
        )

    @extend_schema(
        parameters=[PalletCodeSerializer],
        request=UpdatePalletMetadataSerializer,
        responses={204: None, **ERRORS},
    )
    def patch(self, request):
        payload = UpdatePalletMetadataSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        catalog_services.update_pallet_metadata(
            request.user, code=self._code(request), **payload.validated_data
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


urlpatterns = [
    path("products/", ProductListView.as_view()),
    path("products/<int:product_id>/", ProductUpdateView.as_view()),
    path("stock/", StockSearchView.as_view()),
    path("stock/pallet/", CatalogPalletView.as_view()),
]

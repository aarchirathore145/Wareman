from rest_framework import serializers

from warehouse.models import Product, RevisedPalletState


class StrictCatalogWrite(serializers.Serializer):
    def to_internal_value(self, data):
        if hasattr(data, "keys"):
            unknown = set(data) - self.fields.keys()
            if unknown:
                raise serializers.ValidationError(
                    {field: ["This field cannot be set here."] for field in sorted(unknown)}
                )
        return super().to_internal_value(data)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Provide at least one editable field.")
        return attrs


class ProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = Product
        fields = ("id", "sku", "display_name", "category_code", "tracks_expiry", "is_active")
        read_only_fields = fields


class CreateProductSerializer(StrictCatalogWrite):
    sku = serializers.CharField(max_length=64)
    display_name = serializers.CharField(max_length=120)
    category_code = serializers.CharField(max_length=32)
    tracks_expiry = serializers.BooleanField()
    is_active = serializers.BooleanField(default=True)


class UpdateProductSerializer(StrictCatalogWrite):
    display_name = serializers.CharField(max_length=120, required=False)
    is_active = serializers.BooleanField(required=False)


class UpdatePalletMetadataSerializer(StrictCatalogWrite):
    display_description = serializers.CharField(required=False, allow_blank=True)
    handling_notes = serializers.CharField(required=False, allow_blank=True)


class StockSearchQuerySerializer(serializers.Serializer):
    q = serializers.CharField(max_length=64)


class PalletCodeSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=32)


class CatalogPalletSerializer(serializers.Serializer):
    code = serializers.CharField()
    state = serializers.ChoiceField(choices=RevisedPalletState.choices)
    category_code = serializers.CharField(allow_null=True)
    display_description = serializers.CharField()
    handling_notes = serializers.CharField()
    receipt_reference = serializers.CharField()
    shipment_reference = serializers.CharField(allow_null=True)
    location_code = serializers.CharField(allow_null=True)


class StockLineSerializer(serializers.Serializer):
    sku = serializers.CharField(allow_null=True)
    product_name = serializers.CharField(allow_null=True)
    lot_code = serializers.CharField(allow_null=True)
    expiry_date = serializers.DateField(allow_null=True)
    units = serializers.CharField(allow_null=True, read_only=True)
    on_hand_units = serializers.CharField(allow_null=True, read_only=True)


class StockSearchResultSerializer(StockLineSerializer):
    code = serializers.CharField()
    state = serializers.ChoiceField(choices=RevisedPalletState.choices)
    location_code = serializers.CharField(allow_null=True)


class CatalogPalletDetailSerializer(CatalogPalletSerializer):
    revision = serializers.CharField()
    lines = StockLineSerializer(many=True)

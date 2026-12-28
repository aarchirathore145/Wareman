from warehouse.mode import WarehouseMode, require_mode


class WarehouseModeView:
    """Authenticate first, then fence all handlers from the other warehouse mode."""

    warehouse_mode: WarehouseMode

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        require_mode(self.warehouse_mode)


class LegacyWarehouseView(WarehouseModeView):
    warehouse_mode = WarehouseMode.LEGACY

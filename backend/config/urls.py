from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from core.views import health, service_index

api_v1 = [
    path("auth/", include("accounts.urls.auth")),
    path("users/", include("accounts.urls.users")),
    path("warehouse/", include("warehouse.revised_views")),
    path("catalog/", include("warehouse.catalog_views")),
    path("dock/", include("warehouse.receiving_views")),
    path("stock/", include("warehouse.placement_views")),
    path("stock-control/", include("warehouse.stock_control_views")),
    path("reports/", include("warehouse.reporting_views")),
    path("history/", include("warehouse.history_views")),
    path("", include("warehouse.urls")),
]

urlpatterns = [
    path("", service_index, name="service-index"),
    path("health/", health, name="health"),
    path("admin/", admin.site.urls),
    path("api/v1/", include(api_v1)),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
]

from django.contrib import admin
from django.urls import include, path, re_path
from django.views import defaults
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from apps.common.exceptions import api_error_view
from apps.common.views import UnknownEndpointView, health

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include("apps.accounts.urls")),
    path("api/v1/", include("apps.branches.urls")),
    path("api/v1/", include("apps.medicines.urls")),
    path("api/v1/", include("apps.inventory.urls")),
    path("api/v1/", include("apps.billing.urls")),
    path("health/", health),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    # Last, so that it only catches URLs nothing else matched.
    re_path(r"^api/", UnknownEndpointView.as_view()),
]

handler400 = api_error_view(
    400, "bad_request", "The request could not be processed.", defaults.bad_request
)
handler500 = api_error_view(
    500, "server_error", "An unexpected error occurred.", defaults.server_error
)

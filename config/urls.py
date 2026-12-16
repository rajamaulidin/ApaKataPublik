from django.contrib import admin
from django.http import HttpResponseNotFound, JsonResponse
from django.urls import include, path, re_path


def healthcheck(request):
    """Return service liveness status."""
    return JsonResponse({"status": "ok"})


def disabled_password_route(request):
    """Block allauth password-management endpoints; password auth is Admin-only."""
    return HttpResponseNotFound()


urlpatterns = [
    path("admin/", admin.site.urls),
    re_path(r"^accounts/password(?:/|$)", disabled_password_route),
    path("accounts/", include("allauth.urls")),
    path("", include("billing.urls")),
    path("", include("dashboard.urls")),
    path("health/", healthcheck, name="healthcheck"),
]

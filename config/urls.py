from django.contrib import admin
from django.http import HttpResponse, HttpResponseNotFound, JsonResponse
from django.urls import include, path, re_path

from billing import views as billing_views

_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect width="64" height="64" rx="14" fill="#C2410C"/>'
    '<text x="32" y="44" text-anchor="middle" font-family="sans-serif" '
    'font-size="36" font-weight="800" fill="#FFFBF2">A</text></svg>'
)


def healthcheck(request):
    """Return service liveness status."""
    return JsonResponse({"status": "ok"})


def favicon_view(request):
    """Serve crisp SVG brand favicon so /favicon.ico never returns 404."""
    response = HttpResponse(_FAVICON_SVG, content_type="image/svg+xml")
    response["Cache-Control"] = "public, max-age=86400"
    return response


def disabled_password_route(request):
    """Block allauth password-management endpoints; password auth is Admin-only."""
    return HttpResponseNotFound()


urlpatterns = [
    path("favicon.ico", favicon_view, name="favicon"),
    path("admin/statistik/", billing_views.admin_analytics, name="admin_analytics"),
    path("admin/", admin.site.urls),
    re_path(r"^accounts/password(?:/|$)", disabled_password_route),
    path("accounts/", include("allauth.urls")),
    path("", include("billing.urls")),
    path("", include("dashboard.urls")),
    path("health/", healthcheck, name="healthcheck"),
]

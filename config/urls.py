from django.contrib import admin
from django.http import JsonResponse
from django.urls import path


def healthcheck(request):
    """Return service liveness status."""
    return JsonResponse({"status": "ok"})


urlpatterns = [
    path("admin/", admin.site.urls),
    path("health/", healthcheck, name="healthcheck"),
]

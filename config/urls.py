from xml.sax.saxutils import escape as xml_escape

from django.conf import settings
from django.contrib import admin
from django.core.cache import cache
from django.db import connection
from django.http import HttpResponse, HttpResponseNotFound, JsonResponse
from django.urls import include, path, re_path, reverse
from django_ratelimit.decorators import ratelimit

from billing import views as billing_views
from config.celery import app as celery_app

if not getattr(admin.site.login, "_akp_ratelimited", False):
    _wrapped_admin_login = ratelimit(key="ip", rate="5/m", method="POST", block=True)(
        admin.site.login
    )
    _wrapped_admin_login._akp_ratelimited = True
    admin.site.login = _wrapped_admin_login

_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect width="64" height="64" rx="14" fill="#C2410C"/>'
    '<text x="32" y="44" text-anchor="middle" font-family="sans-serif" '
    'font-size="36" font-weight="800" fill="#FFFBF2">A</text></svg>'
)


def healthcheck(request):
    """Verify PostgreSQL/DB, cache/Redis, and Celery worker liveness without leaking secrets."""
    checks: dict[str, str] = {}
    healthy = True

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "error"
        healthy = False

    try:
        cache.set("akp:healthcheck:ping", "1", timeout=15)
        if cache.get("akp:healthcheck:ping") == "1":
            checks["cache"] = "ok"
        else:
            checks["cache"] = "error"
            healthy = False
    except Exception:
        checks["cache"] = "error"
        healthy = False

    if getattr(settings, "REDIS_URL", None) and not getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
        try:
            pong = celery_app.control.ping(timeout=1.5)
            if pong:
                checks["celery"] = "ok"
            else:
                checks["celery"] = "error"
                healthy = False
        except Exception:
            checks["celery"] = "error"
            healthy = False
    else:
        checks["celery"] = "skipped_eager"

    status_code = 200 if healthy else 503
    return JsonResponse(
        {"status": "ok" if healthy else "degraded", "checks": checks},
        status=status_code,
    )


def favicon_view(request):
    """Serve crisp SVG brand favicon so /favicon.ico never returns 404."""
    response = HttpResponse(_FAVICON_SVG, content_type="image/svg+xml")
    response["Cache-Control"] = "public, max-age=86400"
    return response


def robots_txt_view(request):
    """Serve crawler policy hiding private user, billing, and admin paths."""
    admin_prefix = getattr(settings, "ADMIN_URL_PATH", "admin/")
    base_url = (getattr(settings, "SITE_BASE_URL", "") or request.build_absolute_uri("/")).rstrip("/")
    lines = [
        "User-agent: *",
        "Allow: /",
        "Disallow: /jobs/",
        "Disallow: /history/",
        "Disallow: /billing/",
        "Disallow: /accounts/",
        f"Disallow: /{admin_prefix}",
        f"Sitemap: {base_url}/sitemap.xml",
    ]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; charset=utf-8")


def sitemap_xml_view(request):
    """Serve XML sitemap of public indexable pages."""
    base_url = (getattr(settings, "SITE_BASE_URL", "") or request.build_absolute_uri("/")).rstrip("/")
    public_routes = [
        ("dashboard:home", "weekly", "1.0"),
        ("dashboard:demo", "weekly", "0.9"),
        ("dashboard:terms", "monthly", "0.4"),
        ("dashboard:privacy", "monthly", "0.4"),
    ]
    url_blocks = []
    for route_name, freq, priority in public_routes:
        loc = xml_escape(f"{base_url}{reverse(route_name)}")
        url_blocks.append(
            f"  <url><loc>{loc}</loc><changefreq>{freq}</changefreq><priority>{priority}</priority></url>"
        )
    xml_body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(url_blocks)
        + "\n</urlset>\n"
    )
    return HttpResponse(xml_body, content_type="application/xml; charset=utf-8")


def disabled_password_route(request):
    """Block allauth password-management endpoints; password auth is Admin-only."""
    return HttpResponseNotFound()


_ADMIN_PREFIX = getattr(settings, "ADMIN_URL_PATH", "admin/")

urlpatterns = [
    path("favicon.ico", favicon_view, name="favicon"),
    path("robots.txt", robots_txt_view, name="robots_txt"),
    path("sitemap.xml", sitemap_xml_view, name="sitemap_xml"),
    path(f"{_ADMIN_PREFIX}statistik/", billing_views.admin_analytics, name="admin_analytics"),
    path(_ADMIN_PREFIX, admin.site.urls),
    re_path(r"^accounts/password(?:/|$)", disabled_password_route),
    path("accounts/", include("allauth.urls")),
    path("", include("billing.urls")),
    path("", include("dashboard.urls")),
    path("health/", healthcheck, name="healthcheck"),
]

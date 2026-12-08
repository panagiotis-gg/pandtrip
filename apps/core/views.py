import hashlib
import logging

from django.db import DatabaseError, connection, transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

logger = logging.getLogger(__name__)


# ATOMIC_REQUESTS would open a transaction before the view runs, so a database outage would
# surface as a 500 before this check could report it.
@transaction.non_atomic_requests
@require_GET
def healthz(request):
    """Report whether the app can reach its database. Exposes no details to the caller."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        logger.exception("Health check failed: database unavailable")
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok"})


@require_GET
def home(request):
    """The trip list for signed-in people, and the login page for everyone else."""
    return redirect("trips:list" if request.user.is_authenticated else "accounts:login")


@require_GET
def manifest(request):
    return render(
        request,
        "core/manifest.webmanifest",
        {"name": _("Trips")},
        content_type="application/manifest+json",
    )


# The files the service worker keeps for offline use.
OFFLINE_FILES = (
    "vendor/bootstrap/bootstrap.min.css",
    "vendor/htmx/htmx.min.js",
    "css/app.css",
    "js/theme.js",
    "js/app.js",
    "js/gestures.js",
    "js/ios.js",
    "js/travel-logic.js",
    "js/travel-store.js",
    "js/travel-sync.js",
    "js/today.js",
    "js/map.js",
    "js/listen.js",
    "js/weather.js",
    "vendor/leaflet/leaflet.js",
    "vendor/leaflet/leaflet.css",
    "vendor/maplibre/maplibre-gl-csp.js",
    "vendor/maplibre/maplibre-gl-csp-worker.js",
    "vendor/maplibre/maplibre-gl.css",
    "vendor/maplibre/leaflet-maplibre-gl.js",
    "icons/icon-192.png",
)


@require_GET
def service_worker(request):
    """Served from the root, because a service worker only controls pages below its own path.

    The cache is named after the versions of the files it keeps, so a deploy that changes any of
    them starts a fresh cache and the old one is removed, instead of piling up on the phone.
    """
    files = [static(name) for name in OFFLINE_FILES]
    version = hashlib.sha256(" ".join(files).encode()).hexdigest()[:12]
    response = render(
        request,
        "core/sw.js",
        {"offline_files": files, "cache_version": version},
        content_type="text/javascript",
    )
    response["Cache-Control"] = "no-cache"
    return response


@require_GET
def offline(request):
    return render(request, "core/offline.html")

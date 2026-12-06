import logging

from django.db import DatabaseError, connection, transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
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


@require_GET
def service_worker(request):
    """Served from the root, because a service worker only controls pages below its own path."""
    response = render(request, "core/sw.js", content_type="text/javascript")
    response["Cache-Control"] = "no-cache"
    return response


@require_GET
def offline(request):
    return render(request, "core/offline.html")

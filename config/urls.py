from django.contrib import admin
from django.urls import include, path

from apps.core.views import healthz, home, manifest, offline, service_worker

urlpatterns = [
    path("", home, name="home"),
    path("accounts/", include("apps.accounts.urls")),
    path("trips/", include("apps.trips.urls")),
    path("places/", include("apps.places.urls")),
    path("imports/", include("apps.imports.urls")),
    path("today/", include("apps.travel.urls")),
    path("admin/", admin.site.urls),
    path("healthz/", healthz, name="healthz"),
    path("manifest.webmanifest", manifest, name="manifest"),
    path("sw.js", service_worker, name="service_worker"),
    path("offline/", offline, name="offline"),
]

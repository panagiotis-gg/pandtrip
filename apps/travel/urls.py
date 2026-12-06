from django.urls import path

from . import views

app_name = "travel"

urlpatterns = [
    path("", views.today, name="today"),
    path("snapshot/", views.snapshot_view, name="snapshot"),
    path("sync/", views.sync_view, name="sync"),
]

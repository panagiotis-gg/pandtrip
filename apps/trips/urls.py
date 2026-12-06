from django.urls import path

from . import views

app_name = "trips"

urlpatterns = [
    path("", views.trip_list, name="list"),
    path("new/", views.trip_new, name="new"),
    path("<int:pk>/", views.trip_detail, name="detail"),
    path("<int:pk>/rename/", views.trip_rename, name="rename"),
    path("<int:pk>/delete/", views.trip_delete, name="delete"),
    path("<int:pk>/cities/add/", views.stop_add, name="stop_add"),
    path("<int:pk>/cities/<int:stop_pk>/", views.stop_edit, name="stop_edit"),
    path("<int:pk>/cities/<int:stop_pk>/remove/", views.stop_remove, name="stop_remove"),
]

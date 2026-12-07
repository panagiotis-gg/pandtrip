from django.urls import path

from . import views

app_name = "places"

urlpatterns = [
    path("", views.place_list, name="list"),
    path("search/", views.place_search, name="search"),
    path("ratings/", views.place_ratings, name="ratings"),
    path("<int:pk>/rating/", views.place_rating, name="rating"),
    path("<int:pk>/card/", views.place_card, name="card"),
    path("link-position/", views.link_position, name="link_position"),
    path("map-search/", views.map_search, name="map_search"),
    path("map-save/", views.map_save, name="map_save"),
    path("map-add/", views.map_add, name="map_add"),
    path("whats-here/", views.whats_here, name="whats_here"),
    path("search/save/", views.place_save, name="save"),
    path("add/", views.place_add, name="add"),
    path("<int:pk>/", views.place_detail, name="detail"),
    path("<int:pk>/status/", views.place_status, name="status"),
    path("<int:pk>/position/", views.place_position, name="position"),
    path("<int:pk>/locate/", views.place_locate, name="locate"),
    path("<int:pk>/nearby/", views.place_nearby, name="nearby"),
    path("<int:pk>/nearby/save/", views.place_nearby_save, name="nearby_save"),
    path("<int:pk>/remove/", views.place_remove, name="remove"),
    path("remove/", views.remove_many, name="remove_many"),
]

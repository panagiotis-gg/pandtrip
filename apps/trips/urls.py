from django.urls import path

from . import views

app_name = "trips"

urlpatterns = [
    path("", views.trip_list, name="list"),
    path("new/", views.trip_new, name="new"),
    path("current/", views.trip_current, name="current"),
    path("add-place/", views.add_place, name="add_place"),
    path("join/<str:token>/", views.trip_join, name="join"),
    path("<int:pk>/", views.trip_detail, name="detail"),
    path("<int:pk>/rename/", views.trip_rename, name="rename"),
    path("<int:pk>/morning-summary/", views.morning_summary, name="morning_summary"),
    path("<int:pk>/delete/", views.trip_delete, name="delete"),
    path("<int:pk>/invite/renew/", views.invite_renew, name="invite_renew"),
    path("<int:pk>/people/<int:member_pk>/remove/", views.member_remove, name="member_remove"),
    path("<int:pk>/leave/", views.trip_leave, name="leave"),
    path("<int:pk>/share-places/", views.share_places, name="share_places"),
    path("<int:pk>/places/<int:saved_pk>/", views.shared_place, name="shared_place"),
    path("<int:pk>/places/<int:saved_pk>/plan/", views.shared_place_plan, name="shared_place_plan"),
    path("<int:pk>/places/<int:saved_pk>/save/", views.shared_place_save, name="shared_place_save"),
    path("<int:pk>/cities/add/", views.stop_add, name="stop_add"),
    path("<int:pk>/cities/<int:stop_pk>/", views.stop_edit, name="stop_edit"),
    path("<int:pk>/cities/<int:stop_pk>/remove/", views.stop_remove, name="stop_remove"),
    path("<int:pk>/cities/<int:stop_pk>/stay/", views.stop_stay, name="stop_stay"),
    path("<int:pk>/cities/<int:stop_pk>/share/", views.city_share, name="city_share"),
    path("shared/<str:token>/", views.city_shared, name="city_shared"),
    path("<int:pk>/days/<str:day>/", views.day_detail, name="day"),
    path("<int:pk>/days/<str:day>/transport/", views.transport_add, name="transport_add"),
    path("<int:pk>/items/<int:item_pk>/", views.item_edit, name="item_edit"),
    path("<int:pk>/items/<int:item_pk>/done/", views.item_done, name="item_done"),
    path("<int:pk>/items/<int:item_pk>/remove/", views.item_remove, name="item_remove"),
    path("<int:pk>/items/<int:item_pk>/mode/", views.item_mode, name="item_mode"),
    path("<int:pk>/items/<int:item_pk>/skip/", views.item_skip, name="item_skip"),
    path("<int:pk>/items/<int:item_pk>/restore/", views.item_restore, name="item_restore"),
    path("<int:pk>/items/<int:item_pk>/delay/", views.item_delay, name="item_delay"),
    path(
        "<int:pk>/cities/<int:stop_pk>/offline-map/",
        views.stop_offline_map,
        name="stop_offline_map",
    ),
]

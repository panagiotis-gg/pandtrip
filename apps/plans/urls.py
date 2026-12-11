from django.urls import path

from . import views

app_name = "plans"

urlpatterns = [
    path("trips/<int:pk>/cities/<int:stop_pk>/", views.plan_start, name="start"),
    path("<int:draft_pk>/", views.draft_detail, name="draft"),
    path("<int:draft_pk>/confirm/", views.draft_confirm, name="confirm"),
    path("<int:draft_pk>/discard/", views.draft_discard, name="discard"),
    path("<int:draft_pk>/items/<int:item_pk>/remove/", views.item_remove, name="item_remove"),
    path("<int:draft_pk>/items/<int:item_pk>/swap/", views.item_swap, name="item_swap"),
    path("<int:draft_pk>/items/<int:item_pk>/day/", views.item_day, name="item_day"),
    path("<int:draft_pk>/items/<int:item_pk>/replace/", views.item_replace, name="item_replace"),
    path("<int:draft_pk>/items/<int:item_pk>/time/", views.item_time, name="item_time"),
]

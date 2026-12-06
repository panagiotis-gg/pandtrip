from django.urls import path

from . import views

app_name = "imports"

urlpatterns = [
    path("", views.upload, name="upload"),
    path("<int:pk>/", views.batch_detail, name="batch"),
    path("<int:pk>/step/", views.batch_step, name="step"),
    path("<int:pk>/lists/", views.confirm_lists, name="confirm_lists"),
    path("<int:pk>/lists/again/", views.rematch_list, name="rematch_list"),
    path("<int:pk>/rows/<int:row_pk>/", views.resolve_row, name="resolve"),
]

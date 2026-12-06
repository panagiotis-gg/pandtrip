from django.urls import path

from . import views

app_name = "imports"

urlpatterns = [
    path("", views.upload, name="upload"),
    path("<int:pk>/", views.batch_detail, name="batch"),
    path("<int:pk>/step/", views.batch_step, name="step"),
    path("<int:pk>/rows/<int:row_pk>/", views.resolve_row, name="resolve"),
]

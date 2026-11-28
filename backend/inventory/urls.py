from django.urls import path

from inventory import views

urlpatterns = [
    path("inventory/imports/inspect", views.ImportInspectView.as_view(), name="import-inspect"),
    path("inventory/imports", views.ImportCreateView.as_view(), name="import-create"),
    path("inventory/imports/<str:import_id>", views.ImportDetailView.as_view(), name="import-detail"),
    path("inventory/imports/<str:import_id>/commit", views.ImportCommitView.as_view(), name="import-commit"),
]

from django.urls import path

from . import views

app_name = "monthly"
urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("export/", views.finance_export, name="export"),
]

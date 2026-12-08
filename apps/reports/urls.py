from django.urls import path

from . import views

app_name = "reports"
urlpatterns = [
    path("mine/", views.mine, name="mine"),
    path("pending/", views.pending, name="pending"),
    path("<uuid:pk>/", views.detail, name="detail"),
    path("<uuid:pk>/withdraw/", views.withdraw, name="withdraw"),
    path("requests/<uuid:pk>/activate/", views.activate_request, name="activate"),
]

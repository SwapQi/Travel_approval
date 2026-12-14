from django.urls import path

from . import views

app_name = "travel"
urlpatterns = [
    path("create/", views.create, name="create"),
    path("travelers/search/", views.traveler_search, name="traveler-search"),
    path("traffic-fee/estimate/", views.traffic_fee_estimate, name="traffic-fee-estimate"),
    path("mine/", views.mine, name="mine"),
    path("check/", views.check, name="check"),
    path("approve/", views.approve_list, name="approve-list"),
    path("management/", views.management, name="management"),
    path("projects/", views.projects, name="projects"),
    path("management/export/", views.management_export, name="management-export"),
    path("management/<uuid:pk>/", views.management_detail, name="management-detail"),
    path("<uuid:pk>/", views.detail, name="detail"),
    path("<uuid:pk>/edit/", views.edit, name="edit"),
    path("<uuid:pk>/change/", views.change_request_view, name="change"),
    path("<uuid:pk>/change/edit/", views.change_edit_view, name="change-edit"),
    path("<uuid:pk>/submit/", views.submit_request, name="submit"),
    path("<uuid:pk>/cost-approve/", views.cost_approve_request, name="cost-approve"),
    path("<uuid:pk>/cost-reject/", views.cost_reject_request, name="cost-reject"),
    path("<uuid:pk>/cost-comment/", views.cost_comment_request, name="cost-comment"),
    path("<uuid:pk>/withdraw/", views.withdraw_request_view, name="withdraw"),
    path("<uuid:pk>/cancel/", views.cancel_request_view, name="cancel"),
    path("<uuid:pk>/approve/", views.approve_request, name="approve-action"),
    path("<uuid:pk>/reject/", views.reject_request, name="reject"),
    path("check/<uuid:pk>/done/", views.check_done, name="check-done"),
]

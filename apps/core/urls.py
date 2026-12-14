from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = "core"
urlpatterns = [
    path("", views.home, name="home"),
    path("overview/", views.overview, name="overview"),
    path("profile/", views.profile, name="profile"),
    path("login/", views.EmployeeLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("password/", views.EmployeePasswordChangeView.as_view(), name="password-change"),
    path("notifications/", views.notifications, name="notifications"),
    path("notifications/<uuid:pk>/read/", views.read_notification, name="notification-read"),
    path("workflow/", views.workflow, name="workflow"),
    path("accounts/", views.accounts, name="accounts"),
    path("identity/", views.switch_identity, name="identity-switch"),
    path("employees/", views.employee_list, name="employee-list"),
    path("employees/new/", views.employee_create, name="employee-create"),
    path("employees/<uuid:pk>/edit/", views.employee_edit, name="employee-edit"),
    path("employees/<uuid:pk>/delete/", views.employee_delete, name="employee-delete"),
    path(
        "employees/<uuid:pk>/reset-password/",
        views.employee_reset_password,
        name="employee-reset-password",
    ),
    path("employees/import/", views.employee_import, name="employee-import"),
    path("travel-levels/", views.travel_levels, name="travel-levels"),
    path("travel-levels/<uuid:pk>/save/", views.travel_level_save, name="travel-level-save"),
    path("reviewers/", views.reviewers, name="reviewers"),
    path("reviewers/add/", views.reviewer_add, name="reviewer-add"),
    path("reviewers/remove/", views.reviewer_remove, name="reviewer-remove"),
    path("reviewers/search/", views.reviewer_search, name="reviewer-search"),
    path("cities/search/", views.city_search, name="city-search"),
    path("audit-logs/", views.audit_logs, name="audit-logs"),
]

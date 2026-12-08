from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import (
    AuditLog,
    CostApproval,
    Department,
    Itinerary,
    Notification,
    ProcessLog,
    Role,
    Traveler,
    TravelRequest,
    TravelType,
    User,
    WorkflowConfiguration,
    WorkflowVersion,
)

admin.site.site_header = "差旅审批系统管理"
admin.site.site_title = "基础数据维护"


class SuperuserAdmin(admin.ModelAdmin):
    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return self.has_module_permission(request)


@admin.register(User)
class EmployeeAdmin(SuperuserAdmin, UserAdmin):
    # 已删除 first_name / last_name / email，必须显式声明字段集，避免沿用 UserAdmin 默认字段。
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        (
            "员工信息",
            {
                "fields": (
                    "display_name",
                    "department",
                    "position",
                    "phone",
                    "eligible_traveler",
                    "travel_level",
                    "roles",
                )
            },
        ),
        (
            "权限",
            {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")},
        ),
        ("重要日期", {"fields": ("last_login", "date_joined")}),
    )
    list_display = ("username", "display_name", "department", "is_active")
    search_fields = ("username", "display_name")


class ReadOnlyAdmin(SuperuserAdmin):
    def get_readonly_fields(self, request, obj=None):
        return tuple(field.name for field in self.model._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


for model in (Department, Role, TravelType):
    admin.site.register(model, SuperuserAdmin)
for model in (
    AuditLog,
    CostApproval,
    Itinerary,
    Notification,
    ProcessLog,
    Traveler,
    TravelRequest,
    WorkflowConfiguration,
    WorkflowVersion,
):
    admin.site.register(model, ReadOnlyAdmin)

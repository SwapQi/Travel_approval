from django.contrib import admin

from .models import Report, ReportDecision


class ReportReadOnlyAdmin(admin.ModelAdmin):
    def has_module_permission(self, request):
        return request.user.is_superuser and request.user.is_active

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(Report, ReportReadOnlyAdmin)
admin.site.register(ReportDecision, ReportReadOnlyAdmin)

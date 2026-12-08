from django.contrib import admin

from .models import ApprovalLog, CheckTask


@admin.register(CheckTask)
class CheckTaskAdmin(admin.ModelAdmin):
    list_display = ("request_id", "checker", "status", "created_at")
    list_filter = ("status",)


@admin.register(ApprovalLog)
class ApprovalLogAdmin(admin.ModelAdmin):
    list_display = ("request_id", "actor", "approved", "created_at")

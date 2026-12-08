import uuid

from django.db import models


class CheckTaskStatus(models.TextChoices):
    PENDING = "PENDING", "待查验"
    DONE = "DONE", "已查验"
    DISMISSED = "DISMISSED", "已忽略"


class CheckTask(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(
        "core.TravelRequest", on_delete=models.CASCADE, related_name="check_tasks"
    )
    checker = models.ForeignKey("core.User", on_delete=models.CASCADE, related_name="check_tasks")
    status = models.CharField(
        max_length=20, choices=CheckTaskStatus.choices, default=CheckTaskStatus.PENDING
    )
    note = models.TextField(blank=True)
    result = models.JSONField(default=dict, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["request", "checker"], name="check_task_per_request_checker"
            )
        ]
        indexes = [models.Index(fields=["checker", "status"], name="check_task_checker_status")]

    def __str__(self):
        return f"{self.request_id} · {self.checker_id} · {self.get_status_display()}"


class ApprovalLog(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(
        "core.TravelRequest", on_delete=models.CASCADE, related_name="approval_logs"
    )
    actor = models.ForeignKey("core.User", on_delete=models.PROTECT)
    approved = models.BooleanField()
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["request", "created_at"])]
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.request_id} · {self.actor_id} · {'通过' if self.approved else '驳回'}"


class ProjectReference(models.Model):
    """项目号与项目名称对照，供出差审批表选择项目时双向带出。"""

    project_no = models.CharField("项目号", max_length=40, unique=True)
    project_name = models.CharField("项目名称", max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["project_no"]
        verbose_name = "项目对照"
        verbose_name_plural = "项目对照"

    def __str__(self):
        return f"{self.project_no} {self.project_name}"

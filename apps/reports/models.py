import uuid

from django.db import models


class ReportStatus(models.TextChoices):
    WAITING = "WAITING", "待激活"
    EDITING = "EDITING", "待填写"
    SUBMITTED = "SUBMITTED", "待签署"
    REVISION = "REVISION", "已驳回待修改"
    SIGNED = "SIGNED", "已签署"
    VOID = "VOID", "已作废"


class Report(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(
        "core.TravelRequest", on_delete=models.PROTECT, related_name="reports"
    )
    traveler = models.ForeignKey("core.Traveler", on_delete=models.PROTECT)
    employee_code = models.CharField(max_length=150)
    status = models.CharField(
        max_length=20, choices=ReportStatus.choices, default=ReportStatus.WAITING
    )
    schema_version = models.PositiveIntegerField(default=1)
    content = models.JSONField(default=dict)
    eas_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    revision = models.PositiveIntegerField(default=0)
    submitted_at = models.DateTimeField(null=True, blank=True)
    signed_at = models.DateTimeField(null=True, blank=True)
    signed_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="signed_reports"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["request", "employee_code"], name="report_per_employee"
            ),
            models.UniqueConstraint(fields=["request", "traveler"], name="report_per_traveler"),
        ]
        indexes = [models.Index(fields=["status", "created_at"])]

    def __str__(self):
        return str(self.pk)


class ReportDecision(models.Model):
    report = models.ForeignKey(Report, on_delete=models.PROTECT, related_name="decisions")
    leader = models.ForeignKey("core.User", on_delete=models.PROTECT)
    revision = models.PositiveIntegerField()
    approved = models.BooleanField()
    comment = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["report", "revision"], name="report_revision_decision")
        ]

    def __str__(self):
        return f"{self.report_id} v{self.revision}"


class ReportEventKind(models.TextChoices):
    """报告全流程节点类型。"""

    DISPATCHED = "dispatched", "报告生成"
    REDISPATCHED = "redispatched", "重新派发"
    DRAFT_SAVED = "draft_saved", "保存草稿"
    SUBMITTED = "submitted", "提交报告"
    WITHDRAWN = "withdrawn", "撤回报告"
    SIGNED = "signed", "领导签署"
    REJECTED = "rejected", "领导驳回"
    VOIDED = "voided", "报告作废"


class ReportEvent(models.Model):
    """报告全流程节点追踪：生成、填写、提交、撤回、签署、驳回、作废。"""

    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="events")
    # 系统自动派发等无人工操作的节点 actor 为空，备注注明系统动作。
    actor = models.ForeignKey(
        "core.User",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="report_events",
    )
    kind = models.CharField(max_length=20, choices=ReportEventKind.choices)
    remark = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["report", "created_at"])]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(kind__in=ReportEventKind.values),
                name="report_event_kind_valid",
            )
        ]

    def __str__(self):
        return f"{self.report_id} {self.kind}"

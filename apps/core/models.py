import uuid

from django.contrib.auth.models import AbstractUser, UserManager
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F, Q

from .enums import RoleCode, Status, TravelLevel, WorkflowMode


class EmployeeUserManager(UserManager):
    """工号账号体系：创建用户时不再写入已删除的 email 字段。"""

    def _create_user(self, username, password, **extra_fields):
        if not username:
            raise ValueError("工号必须设置。")
        user = self.model(username=self.model.normalize_username(username), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(username, password, **extra_fields)

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if extra_fields.get("is_staff") is not True:
            raise ValueError("超级用户必须 is_staff=True。")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("超级用户必须 is_superuser=True。")
        return self._create_user(username, password, **extra_fields)


class Department(models.Model):
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT)
    in_scope = models.BooleanField(default=True)
    # 纳入预算与财务统计的二级部门；其下子部门在统计时归并到这里。
    budget_scope = models.BooleanField("纳入预算统计", default=False)
    leaders = models.ManyToManyField("User", blank=True, related_name="led_departments")

    def __str__(self):
        return self.name


class Role(models.Model):
    code = models.CharField(max_length=40, unique=True, choices=RoleCode.choices)
    name = models.CharField(max_length=80)

    def __str__(self):
        return self.name


class User(AbstractUser):
    # 系统以工号唯一标识员工、用 display_name 展示中文姓名，Django 默认英文名与邮箱字段无业务用途。
    first_name = None
    last_name = None
    email = None
    REQUIRED_FIELDS = []
    objects = EmployeeUserManager()

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    display_name = models.CharField(max_length=100, blank=True)
    department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.PROTECT)
    position = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    eligible_traveler = models.BooleanField(default=False)
    travel_level = models.CharField(
        max_length=1, choices=TravelLevel.choices, default=TravelLevel.C
    )
    # 批量导入的账号初始密码为工号，首次登录必须改密后方可继续使用系统。
    must_change_password = models.BooleanField(default=False, editable=False)
    roles = models.ManyToManyField(Role, blank=True, related_name="users")

    def __str__(self):
        return self.display_name or self.username


class TravelType(models.Model):
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=80)
    cost_department = models.ForeignKey(Department, on_delete=models.PROTECT)
    checkers = models.ManyToManyField(User, blank=True, related_name="checked_types")
    active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class City(models.Model):
    """全国客运城市基础数据：约束出差城市填写，并映射到 12306 车站三字码。"""

    name = models.CharField("城市名称", max_length=60, unique=True)
    pinyin = models.CharField("拼音", max_length=80, blank=True)
    py_short = models.CharField("简拼", max_length=40, blank=True)
    station_name = models.CharField("代表车站", max_length=80, blank=True)
    station_code = models.CharField("车站三字码", max_length=10, blank=True)
    is_major = models.BooleanField("主要（一线）城市", default=False)
    active = models.BooleanField("启用", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "城市"
        verbose_name_plural = "城市"

    def __str__(self):
        return self.name


class WorkflowVersion(models.Model):
    """流程版本不可修改，配置切换创建新版本。"""

    mode = models.CharField(max_length=20, choices=WorkflowMode.choices)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(User, null=True, on_delete=models.PROTECT)

    def __str__(self):
        return f"v{self.pk} {self.get_mode_display()}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("流程版本不可修改，请创建新版本。")
        return super().save(*args, **kwargs)


class WorkflowConfiguration(models.Model):
    key = models.CharField(max_length=30, primary_key=True, default="default", editable=False)
    current_version = models.ForeignKey(WorkflowVersion, on_delete=models.PROTECT)

    def __str__(self):
        return self.key


class TravelRequest(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request_no = models.CharField(max_length=40, unique=True, null=True, blank=True)
    initiator = models.ForeignKey(User, on_delete=models.PROTECT, related_name="initiated_requests")
    initiator_department = models.ForeignKey(
        Department, on_delete=models.PROTECT, related_name="initiated_requests"
    )
    contact_name = models.CharField(max_length=100)
    contact_phone = models.CharField(max_length=40, blank=True)
    travel_type = models.ForeignKey(TravelType, on_delete=models.PROTECT)
    cost_department = models.ForeignKey(
        Department, on_delete=models.PROTECT, related_name="cost_requests", editable=False
    )
    starts_on = models.DateField()
    ends_on = models.DateField()
    departure_city = models.ForeignKey(
        City,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="出发城市",
    )
    project_name = models.CharField(max_length=200, blank=True)
    project_no = models.CharField(max_length=100, blank=True)
    task_source = models.CharField(max_length=200, blank=True)
    objectives = models.TextField(blank=True)
    plan = models.TextField(blank=True)
    traffic_fee = models.DecimalField(
        "交通费（单人预估）", max_digits=12, decimal_places=2, default=0
    )
    reserved_estimate = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, editable=False
    )
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.DRAFT)
    workflow_version = models.ForeignKey(
        WorkflowVersion, null=True, blank=True, on_delete=models.PROTECT, editable=False
    )
    revision = models.PositiveIntegerField(default=0, editable=False)
    submitted_at = models.DateTimeField(null=True, blank=True, editable=False)
    closed_at = models.DateTimeField(null=True, blank=True, editable=False)
    # 变更申请快照：进入变更时记录原状态与预算基准，供免审恢复与预算比对。
    change_from_status = models.CharField(max_length=30, blank=True, default="", editable=False)
    change_base_estimate = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, editable=False
    )
    change_reason = models.TextField(blank=True, editable=False)
    change_started_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(ends_on__gte=F("starts_on")), name="request_dates")
        ]
        indexes = [
            models.Index(fields=["status", "closed_at"]),
            # 派差审批台按「状态 + 费用承担部门」筛选。
            models.Index(fields=["status", "cost_department"], name="request_status_cost_dept"),
            # 「我的出差申请」按牵头人 + 创建时间倒序；各审批台按状态 + 创建时间分页。
            models.Index(fields=["initiator", "created_at"], name="request_initiator_created"),
            models.Index(fields=["status", "created_at"], name="request_status_created"),
        ]

    def __str__(self):
        return self.request_no or str(self.pk)

    def save(self, *args, **kwargs):
        self.cost_department_id = self.travel_type.cost_department_id
        if not self._state.adding:
            old = type(self).objects.get(pk=self.pk)
            if old.status != self.status:
                raise ValidationError("状态只能通过 core.api.transition 修改。")
            if old.workflow_version_id != self.workflow_version_id:
                raise ValidationError("流程版本只能在首次提交时固定。")
            for name in (
                "request_no",
                "revision",
                "submitted_at",
                "closed_at",
                "change_from_status",
                "change_base_estimate",
                "change_reason",
                "change_started_at",
                "reserved_estimate",
            ):
                if getattr(old, name) != getattr(self, name):
                    raise ValidationError("编号及流程记录只能通过 core 服务修改。")
            if old.status not in {Status.DRAFT, Status.REVISION, Status.CHANGING}:
                fields = (
                    "initiator_id",
                    "initiator_department_id",
                    "travel_type_id",
                    "cost_department_id",
                    "contact_name",
                    "contact_phone",
                    "starts_on",
                    "ends_on",
                    "departure_city_id",
                    "project_name",
                    "project_no",
                    "task_source",
                    "objectives",
                    "plan",
                    "traffic_fee",
                )
                if any(getattr(old, name) != getattr(self, name) for name in fields):
                    raise ValidationError("只有草稿和驳回待修改单据可以编辑。")
        elif self.status != Status.DRAFT or self.workflow_version_id or self.request_no:
            raise ValidationError("新单据只能是未提交的草稿。")
        if kwargs.get("update_fields"):
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"cost_department"}
        return super().save(*args, **kwargs)


class EditableRequestChild:
    @transaction.atomic
    def save(self, *args, **kwargs):
        req = TravelRequest.objects.select_for_update().get(pk=self.request_id)
        if req.status not in {Status.DRAFT, Status.REVISION, Status.CHANGING}:
            raise ValidationError("只有草稿或驳回待修改单据可编辑人员和行程。")
        self.full_clean()
        return super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        req = TravelRequest.objects.select_for_update().get(pk=self.request_id)
        if req.status not in {Status.DRAFT, Status.REVISION, Status.CHANGING}:
            raise ValidationError("已提交单据不能删除人员或行程。")
        return super().delete(*args, **kwargs)


class Itinerary(EditableRequestChild, models.Model):
    request = models.ForeignKey(TravelRequest, on_delete=models.CASCADE, related_name="itineraries")
    starts_on = models.DateField()
    ends_on = models.DateField()
    from_city = models.ForeignKey(
        City, on_delete=models.PROTECT, related_name="+", verbose_name="出发城市"
    )
    to_city = models.ForeignKey(
        City, on_delete=models.PROTECT, related_name="+", verbose_name="到达城市"
    )
    task = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(ends_on__gte=F("starts_on")), name="itinerary_dates")
        ]

    def __str__(self):
        return f"{self.from_city} → {self.to_city} {self.starts_on}"


class Traveler(EditableRequestChild, models.Model):
    request = models.ForeignKey(TravelRequest, on_delete=models.CASCADE, related_name="travelers")
    user = models.ForeignKey(User, on_delete=models.PROTECT)
    employee_code = models.CharField(max_length=150)
    name = models.CharField(max_length=100)
    assignment = models.TextField(blank=True)
    # 变更申请移除人员时保留原行并标记，报告继续关联，页面按当前人员过滤。
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["request", "user"], name="unique_request_traveler"),
            models.UniqueConstraint(
                fields=["request", "employee_code"], name="unique_request_code"
            ),
        ]

    def __str__(self):
        return f"{self.request_id} {self.employee_code}"

    def clean(self):
        super().clean()
        if self.user_id:
            if self.employee_code != self.user.username:
                raise ValidationError("工号必须与账号一致。")
            if not self.user.is_active or not self.user.eligible_traveler:
                raise ValidationError("该人员不在可填报范围内。")
            if not self.user.department_id or not self.user.department.in_scope:
                raise ValidationError("该人员的所属部门未维护或不在管控范围内。")


class ProcessLog(models.Model):
    request = models.ForeignKey(TravelRequest, on_delete=models.PROTECT, related_name="logs")
    actor = models.ForeignKey(User, null=True, on_delete=models.PROTECT)
    from_status = models.CharField(max_length=30, blank=True)
    to_status = models.CharField(max_length=30, blank=True)
    kind = models.CharField(max_length=50, default="core.transition")
    reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["request", "created_at"], name="process_log_req_created")]

    def __str__(self):
        return f"{self.request_id} {self.kind}"


class CostApproval(models.Model):
    request = models.ForeignKey(TravelRequest, on_delete=models.PROTECT)
    revision = models.PositiveIntegerField()
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    approved = models.BooleanField(default=True)
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["request", "revision"], name="one_cost_approval")
        ]
        # 费用审核台「已审批记录」按审核人 + 时间倒序分页。
        indexes = [models.Index(fields=["actor", "created_at"], name="cost_approval_actor_created")]

    def __str__(self):
        return f"{self.request_id} v{self.revision}"


class Notification(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="notifications")
    request = models.ForeignKey(TravelRequest, on_delete=models.PROTECT)
    kind = models.CharField(max_length=80)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "read_at"])]

    def __str__(self):
        return f"{self.pk} {self.kind}"


class AuditLog(models.Model):
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    action = models.CharField(max_length=80)
    detail = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        # 操作日志按时间倒序分页，补索引避免全表排序。
        indexes = [models.Index(fields=["created_at"], name="audit_log_created")]

    def __str__(self):
        return f"{self.action} {self.pk}"


class RequestSequence(models.Model):
    month = models.CharField(max_length=6, primary_key=True)
    value = models.PositiveIntegerField(default=0)

    def __str__(self):
        return self.month

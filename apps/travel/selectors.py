"""travel 查询层 —— 贺皇负责。"""

from datetime import timedelta

from django.db.models import Count, Prefetch, Q
from django.utils import timezone

from apps.core.api import CostApproval, Itinerary, Relation, Status, TravelRequest, relations_of

# 「我的出差申请」列表只展示最近 3 个月创建的单据。
RECENT_DAYS = 90

# 审批台列表概览需要的行程，避免逐单查询。
_ORDERED_ITINERARIES = Prefetch("itineraries", queryset=Itinerary.objects.order_by("starts_on"))


def my_requests(user, days=RECENT_DAYS):
    """出差牵头人最近 3 个月发起的单据列表（按创建时间倒序）。"""
    # 用 datetime 区间而非 created_at__date，保留索引可用性。
    since = timezone.now() - timedelta(days=days)
    return (
        TravelRequest.objects.filter(initiator=user, created_at__gte=since)
        .select_related("travel_type")
        .annotate(traveler_count=Count("travelers", filter=Q(travelers__removed_at__isnull=True)))
        .order_by("-created_at", "-submitted_at")
    )


def management_requests(filters=None):
    """管理端全量申请单查询：不按当前用户过滤，仅应用页面筛选条件。

    筛选口径：出差开始日期区间、费用承担部门、项目名称、项目号；查询条件为空时不过滤。
    """
    from .models import ApprovalLog, CheckTask

    filters = filters or {}
    queryset = (
        TravelRequest.objects.select_related(
            "initiator", "initiator_department", "cost_department", "travel_type"
        )
        .prefetch_related(
            Prefetch(
                "costapproval_set",
                queryset=CostApproval.objects.select_related("actor").order_by("created_at"),
            ),
            Prefetch(
                "approval_logs",
                queryset=ApprovalLog.objects.select_related("actor").order_by("created_at"),
            ),
            Prefetch(
                "check_tasks",
                queryset=CheckTask.objects.select_related("checker").order_by("created_at"),
            ),
        )
        .order_by("-created_at")
    )
    if filters.get("request_id"):
        queryset = queryset.filter(pk=filters["request_id"])
    if filters.get("date_from"):
        queryset = queryset.filter(starts_on__gte=filters["date_from"])
    if filters.get("date_to"):
        queryset = queryset.filter(starts_on__lte=filters["date_to"])
    if filters.get("department_id"):
        queryset = queryset.filter(cost_department_id=filters["department_id"])
    if filters.get("project_name"):
        queryset = queryset.filter(project_name__icontains=filters["project_name"])
    if filters.get("project_no"):
        queryset = queryset.filter(project_no__icontains=filters["project_no"])
    return queryset


def check_tasks_for(user):
    """费用审核员的查验待办。

    只返回：指派给当前用户、单据状态允许查验（已提交但未过审核阶段）。
    指派记录（CheckTask.checker）本身就是权威依据，含按角色派生出的财务成本管理员。
    """
    from .models import CheckTask, CheckTaskStatus

    return (
        CheckTask.objects.select_related(
            "request",
            "request__initiator",
            "request__travel_type",
            "request__cost_department",
        )
        .prefetch_related(
            Prefetch(
                "request__itineraries",
                queryset=Itinerary.objects.order_by("starts_on"),
            ),
        )
        .filter(checker=user)
        .filter(
            Q(
                status=CheckTaskStatus.PENDING,
                request__status__in=[
                    Status.PENDING_COST_APPROVAL,
                    Status.PENDING_APPROVAL,
                ],
            )
            # 已查验但尚未做费用审批决定的单据仍需留在待办，避免误点查验后单据消失。
            | Q(
                status=CheckTaskStatus.DONE,
                request__status=Status.PENDING_COST_APPROVAL,
                request__travel_type__checkers=user,
            )
        )
        .distinct()
        .order_by("-created_at")
    )


def approval_tasks_for(user):
    """派差审批待办：由数据库按「费用承担部门领导」过滤，避免逐单判关系。"""
    if not user.is_authenticated or not user.is_active:
        return TravelRequest.objects.none()
    return (
        TravelRequest.objects.filter(
            status=Status.PENDING_APPROVAL,
            cost_department__leaders=user,
        )
        .select_related("cost_department", "initiator", "travel_type")
        .prefetch_related(_ORDERED_ITINERARIES)
        .distinct()
        .order_by("-created_at")
    )


def approval_history_for(user):
    """当前用户已作出的派差审批决定（同意 / 驳回），按时间倒序。"""
    from .models import ApprovalLog

    return (
        ApprovalLog.objects.filter(actor=user)
        .select_related(
            "request",
            "request__initiator",
            "request__travel_type",
            "request__cost_department",
        )
        .prefetch_related(
            Prefetch(
                "request__itineraries",
                queryset=Itinerary.objects.order_by("starts_on"),
            ),
        )
        .order_by("-created_at")
    )


def pending_tasks_for(user) -> list:
    """聚合所有 travel 侧待办（查验 + 派差审批），供跨模块聚合。"""
    tasks = []
    for t in check_tasks_for(user):
        tasks.append({"type": "check", "task": t, "request": t.request})
    for r in approval_tasks_for(user):
        tasks.append({"type": "approve", "request": r})
    return tasks


def can_approve(user, req) -> bool:
    """当前用户能否对这单执行派差审批（PENDING_APPROVAL + COST_LEADER 关系）。"""
    if req.status != Status.PENDING_APPROVAL:
        return False
    return Relation.COST_LEADER in relations_of(user, req)


def can_revise(user, req) -> bool:
    """当前用户能否修改这单（DRAFT/REVISION + 我是 initiator）。"""
    return req.initiator_id == user.pk and req.status in {Status.DRAFT, Status.REVISION}


def can_change(user, req) -> bool:
    """当前用户能否发起变更申请（仅牵头人，提交后未最终通过前均可修改）。"""
    return req.initiator_id == user.pk and req.status in {
        Status.PENDING_COST_APPROVAL,
        Status.PENDING_APPROVAL,
        Status.APPROVED,
        Status.REPORTING,
    }


def can_check(user, req) -> bool:
    """当前用户能否查验这单（CHECKER 关系 + 状态允许查验）。"""
    if req.status not in {Status.PENDING_COST_APPROVAL, Status.PENDING_APPROVAL}:
        return False
    return Relation.CHECKER in relations_of(user, req)

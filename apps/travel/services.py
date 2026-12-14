"""travel 服务层 —— 贺皇负责的核心编排。"""

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Max, Min
from django.utils import timezone

from apps.core.api import (
    AlreadyHandled,
    BusinessRuleError,
    Status,
    Traveler,
    WorkflowMode,
    checkers_of,
    current_workflow_mode,
    transition,
)
from apps.reports.api import dispatch

from .models import ApprovalLog, CheckTask, CheckTaskStatus
from .traffic import apply_to_request


def _itinerary_bounds(itinerary_forms):
    """按行程汇总整单起止日期：最早到达日 ~ 最晚离开日。"""
    starts, ends = [], []
    for form in itinerary_forms.forms:
        if not form.cleaned_data or form.cleaned_data.get("DELETE"):
            continue
        starts.append(form.cleaned_data["starts_on"])
        ends.append(form.cleaned_data["ends_on"])
    return (min(starts), max(ends)) if starts else (None, None)


def _sync_children(req, itinerary_forms, traveler_forms, *, soft_remove=False):
    """保存行程与人员；变更场景下被移除的人员保留原行并标记 removed_at。"""
    for forms in (itinerary_forms, traveler_forms):
        forms.instance = req
        changed = forms.save(commit=False)
        for removed in forms.deleted_objects:
            if soft_remove and isinstance(removed, Traveler):
                removed.removed_at = timezone.now()
                removed.save(update_fields=["removed_at"])
            else:
                removed.delete()
        for child in changed:
            child.request = req
            if isinstance(child, Traveler):
                child.employee_code = child.user.username
                child.name = child.user.display_name or child.user.username
                # 同一人曾被移除后重新加入：复用历史行，避免唯一约束冲突。
                existing = (
                    Traveler.objects.filter(request=req, employee_code=child.employee_code)
                    .exclude(pk=child.pk)
                    .first()
                )
                if existing:
                    existing.user = child.user
                    existing.name = child.name
                    existing.assignment = child.assignment
                    existing.removed_at = None
                    existing.save()
                    continue
            child.save()
    # 起止日期由行程自动汇总，页面不再单独填写预计往返时间。
    from apps.core.api import TravelRequest

    bounds = req.itineraries.aggregate(starts_on=Min("starts_on"), ends_on=Max("ends_on"))
    if bounds["starts_on"] and bounds["ends_on"]:
        TravelRequest.objects.filter(pk=req.pk).update(
            starts_on=bounds["starts_on"], ends_on=bounds["ends_on"]
        )
        req.starts_on = bounds["starts_on"]
        req.ends_on = bounds["ends_on"]


@transaction.atomic
def save_application(req, actor, itinerary_forms, traveler_forms, *, submit_now=False):
    """原子保存申请和全部行程/人员，选择提交时再进入差前审批。"""
    from apps.core.api import TravelRequest

    if not actor.is_active or not actor.department_id or not actor.department.in_scope:
        raise PermissionDenied
    if not req._state.adding:
        current = TravelRequest.objects.select_for_update().get(pk=req.pk)
        if current.initiator_id != actor.pk or current.status not in {
            Status.DRAFT,
            Status.REVISION,
        }:
            raise PermissionDenied
    else:
        req.initiator = actor
        req.initiator_department = actor.department
    req.starts_on, req.ends_on = _itinerary_bounds(itinerary_forms)
    req.save()
    _sync_children(req, itinerary_forms, traveler_forms)
    # 行程与出发城市确定后自动计算 1 人往返交通费；取价失败时保留人工/上次金额。
    apply_to_request(req)
    if submit_now:
        submit(req, actor)
    return req


@transaction.atomic
def start_change(req, actor, reason=""):
    """牵头人发起变更申请：进入变更编辑态并记录预算基准。"""
    from apps.core.api import TravelRequest

    locked = TravelRequest.objects.select_for_update(of=("self",)).get(pk=req.pk)
    if locked.initiator_id != actor.pk:
        raise PermissionDenied
    if locked.status not in {
        Status.PENDING_COST_APPROVAL,
        Status.PENDING_APPROVAL,
        Status.APPROVED,
        Status.REPORTING,
    }:
        raise BusinessRuleError("当前状态不能发起变更申请。")
    reason = (reason or "").strip()
    if len(reason) > 5000:
        raise BusinessRuleError("变更说明不能超过 5000 字。")
    transition(locked, Status.CHANGING, actor, reason)
    locked.refresh_from_db()
    return locked


@transaction.atomic
def save_change(req, actor, itinerary_forms, traveler_forms):
    """暂存变更内容：不推进状态，仍停留在变更申请中，等待提交。"""
    from apps.core.api import TravelRequest

    locked = TravelRequest.objects.select_for_update(of=("self",)).get(pk=req.pk)
    if locked.initiator_id != actor.pk:
        raise PermissionDenied
    if locked.status != Status.CHANGING:
        raise AlreadyHandled("当前单据不在变更申请中。")

    req.starts_on, req.ends_on = _itinerary_bounds(itinerary_forms)
    req.save()
    _sync_children(req, itinerary_forms, traveler_forms, soft_remove=True)
    apply_to_request(req)
    if not req.travelers.filter(removed_at__isnull=True).exists():
        raise BusinessRuleError("请至少保留一名出差人员。")
    return req


@transaction.atomic
def submit_change(req, actor, itinerary_forms, traveler_forms, *, reason=""):
    """提交变更：预算增加重走审批，未增加则免审恢复到变更前状态。"""
    from apps.budget.api import estimate
    from apps.core.api import TravelRequest

    locked = TravelRequest.objects.select_for_update(of=("self",)).get(pk=req.pk)
    if locked.initiator_id != actor.pk:
        raise PermissionDenied
    if locked.status != Status.CHANGING:
        raise AlreadyHandled("当前单据不在变更申请中。")

    req.starts_on, req.ends_on = _itinerary_bounds(itinerary_forms)
    req.save()
    _sync_children(req, itinerary_forms, traveler_forms, soft_remove=True)
    apply_to_request(req)
    if not req.travelers.filter(removed_at__isnull=True).exists():
        raise BusinessRuleError("请至少保留一名出差人员。")

    locked.refresh_from_db()
    increased = estimate(locked) > (locked.change_base_estimate or 0)
    reason = (reason or "").strip()
    if increased:
        # 重新审批需要审核员重新查验，重置此前已完成的查验任务。
        for checker in checkers_of(locked.travel_type):
            task, _ = CheckTask.objects.get_or_create(request=locked, checker=checker)
            task.status = CheckTaskStatus.PENDING
            task.note = ""
            task.result = {}
            task.completed_at = None
            task.save(update_fields=["status", "note", "result", "completed_at"])
        workflow_mode = (
            locked.workflow_version.mode if locked.workflow_version else current_workflow_mode()
        )
        if workflow_mode == WorkflowMode.APPROVAL:
            target = Status.PENDING_COST_APPROVAL
        else:
            cost_ids = set(
                locked.cost_department.leaders.filter(is_active=True).values_list("pk", flat=True)
            )
            dept_ids = set(
                locked.initiator_department.leaders.filter(is_active=True).values_list(
                    "pk", flat=True
                )
            )
            target = Status.APPROVED if (cost_ids & dept_ids) else Status.PENDING_APPROVAL
        transition(locked, target, actor, reason or "变更后费用增加，重新提交审批")
        if target == Status.APPROVED:
            dispatch(locked)
    else:
        target = locked.change_from_status or Status.PENDING_APPROVAL
        transition(locked, target, actor, reason or "变更后费用未增加，自动通过")
        if target in {Status.APPROVED, Status.REPORTING}:
            dispatch(locked)

    return increased


@transaction.atomic
def submit(req, actor):
    """提交审批书：建立审核任务并进入对应审批状态。

    费用审批模式：目标 PENDING_COST_APPROVAL。
    只读查验模式：比对领导集合，交集非空直接 APPROVED（自动跳过派差），无交集 PENDING_APPROVAL。
    预算只在差前最终通过时处理，不在提交或驳回时扣减。
    """
    # 锁单据 + 检查当前状态是否允许提交
    from apps.core.api import TravelRequest

    locked = (
        TravelRequest.objects.select_for_update(of=("self",))
        .select_related("workflow_version")
        .get(pk=req.pk)
    )
    if locked.status not in {Status.DRAFT, Status.REVISION}:
        raise AlreadyHandled("该单已提交或已审批，无法再次提交。")

    # 建查验任务（同一审核员不重复建）
    checkers = checkers_of(locked.travel_type)
    if not checkers:
        raise BusinessRuleError("该出差类型尚未配置有效费用审核员，请联系管理员。")
    # 类型变更或驳回重提时，作废不再属于该类型的待查验任务
    CheckTask.objects.filter(request=locked, status=CheckTaskStatus.PENDING).exclude(
        checker__in=checkers
    ).update(status=CheckTaskStatus.DISMISSED)
    for checker in checkers:
        CheckTask.objects.get_or_create(request=locked, checker=checker)

    # 决定目标状态
    workflow_mode = (
        locked.workflow_version.mode if locked.workflow_version else current_workflow_mode()
    )

    if workflow_mode == WorkflowMode.APPROVAL:
        target = Status.PENDING_COST_APPROVAL
    else:
        # 只读查验：先比对领导集合确定目标，避免 transition 因比对不匹配报错
        cost_ids = set(
            locked.cost_department.leaders.filter(is_active=True).values_list("pk", flat=True)
        )
        dept_ids = set(
            locked.initiator_department.leaders.filter(is_active=True).values_list("pk", flat=True)
        )
        has_overlap = bool(cost_ids & dept_ids)
        target = Status.APPROVED if has_overlap else Status.PENDING_APPROVAL

    # 执行 transition
    transition(locked, target, actor, reason="提交审批书")

    # 自动跳过派差时，transition 已经转到 APPROVED，需要派发报告
    if target == Status.APPROVED:
        dispatch(locked)

    locked.refresh_from_db()
    return locked.status


@transaction.atomic
def cancel(req, actor, reason) -> None:
    """牵头人取消已通过或报告中的单据，作废全部报告并释放预算预占。

    只有本单牵头人可以发起；取消原因必填。状态流转、报告作废和预算释放
    统一由 core.transition 的取消分支完成，避免绕开状态机。
    """
    from apps.core.api import TravelRequest

    locked = TravelRequest.objects.select_for_update(of=("self",)).get(pk=req.pk)
    if locked.initiator_id != actor.pk:
        raise PermissionDenied
    if locked.status not in {
        Status.REVISION,
        Status.PENDING_COST_APPROVAL,
        Status.PENDING_APPROVAL,
        Status.APPROVED,
        Status.REPORTING,
    }:
        raise BusinessRuleError("当前单据状态不能取消出差。")
    reason = (reason or "").strip()
    if not reason or len(reason) > 5000:
        raise BusinessRuleError("取消出差必须填写有效原因。")
    transition(locked, Status.CANCELLED, actor, reason)
    locked.refresh_from_db()


@transaction.atomic
def approve(req, actor, comment="") -> None:
    """费用承担部门领导派差审批通过。

    要求当前状态 PENDING_APPROVAL，actor 是本单 COST_LEADER 关系。
    transition 到 APPROVED 后派发报告待办。
    """
    from apps.core.api import TravelRequest

    locked = (
        TravelRequest.objects.select_for_update(of=("self",))
        .select_related("workflow_version")
        .get(pk=req.pk)
    )
    if locked.status != Status.PENDING_APPROVAL:
        raise AlreadyHandled("该单已被处理。")

    # 先流转再落审批意见：transition 内部会校验 COST_LEADER 关系与领导集合比对，
    # 校验失败时不写入任何审批记录，避免出现「有记录却未流转」的错觉。
    transition(locked, Status.APPROVED, actor, reason=comment or "派差审批通过")
    ApprovalLog.objects.create(request=locked, actor=actor, approved=True, comment=comment)

    # 派发报告待办
    dispatch(locked)


@transaction.atomic
def reject(req, actor, reason) -> None:
    """费用承担部门领导派差审批驳回，回到 REVISION。"""
    from apps.core.api import TravelRequest

    locked = (
        TravelRequest.objects.select_for_update(of=("self",))
        .select_related("workflow_version")
        .get(pk=req.pk)
    )
    if locked.status != Status.PENDING_APPROVAL:
        raise AlreadyHandled("该单已被处理。")
    if not reason or not reason.strip():
        raise BusinessRuleError("驳回必须填写原因。")

    # 先流转再落审批意见，保证审批记录与状态流转一一对应。
    transition(locked, Status.REVISION, actor, reason=reason)
    ApprovalLog.objects.create(request=locked, actor=actor, approved=False, comment=reason)

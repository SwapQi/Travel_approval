from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from apps.core.api import (
    AlreadyHandled,
    BusinessRuleError,
    ProcessLog,
    Relation,
    Status,
    TravelRequest,
    User,
    cost_leaders_of,
    notify,
    require_approval_actor,
    transition,
)

from .forms import ReportForm
from .models import Report, ReportDecision, ReportEvent, ReportEventKind, ReportStatus
from .selectors import all_signed


def _record_event(report: Report, actor: User | None, kind: str, remark: str = "") -> None:
    """记录报告流程节点：操作人、操作时间与操作备注。"""
    ReportEvent.objects.create(report=report, actor=actor, kind=kind, remark=remark)


@transaction.atomic
def dispatch(req: TravelRequest) -> None:
    """差前审批完成后，按当前人员幂等派发报告；变更时增量同步并处理移除人员。"""
    locked = TravelRequest.objects.select_for_update().get(pk=req.pk)
    if locked.status not in {Status.APPROVED, Status.REPORTING, Status.CLOSED}:
        raise BusinessRuleError("差前审批通过后才能派发报告。")
    current = list(locked.travelers.filter(removed_at__isnull=True).select_related("user"))
    if not current:
        raise BusinessRuleError("没有出差人员，不能派发报告。")
    for person in current:
        person.full_clean()
        report, created = Report.objects.get_or_create(
            request=locked,
            employee_code=person.employee_code,
            defaults={"traveler": person, "status": ReportStatus.EDITING},
        )
        if not created and report.traveler_id != person.pk:
            report.traveler = person
            report.save(update_fields=["traveler"])
        if created:
            _record_event(
                report,
                None,
                ReportEventKind.DISPATCHED,
                "差前审批通过，系统自动生成待填写的出差报告。",
            )
            notify(
                [person.user_id],
                "reports.dispatched",
                locked,
                "出差报告待办已派发，请填写本人报告。",
            )
        elif report.status in {ReportStatus.WAITING, ReportStatus.VOID}:
            report.status = ReportStatus.EDITING
            report.save(update_fields=["status"])
            _record_event(
                report, None, ReportEventKind.REDISPATCHED, "报告重新派发，请填写本人报告。"
            )
            notify(
                [person.user_id],
                "reports.dispatched",
                locked,
                "出差报告待办已重新派发，请填写本人报告。",
            )
    # 已移除人员：未签署报告作废，已签署报告保留用于审计。
    removed_ids = list(
        locked.travelers.filter(removed_at__isnull=False).values_list("pk", flat=True)
    )
    if removed_ids:
        Report.objects.filter(request=locked, traveler_id__in=removed_ids).exclude(
            status__in=[ReportStatus.SIGNED, ReportStatus.VOID]
        ).update(status=ReportStatus.VOID)
    if locked.status == Status.APPROVED:
        transition(locked, Status.REPORTING, locked.initiator, "差前审批完成，系统自动开放个人报告")
    req.refresh_from_db()


@transaction.atomic
def void_reports(req: TravelRequest, actor: User, reason: str) -> int:
    """取消出差时作废全部报告；保留内容与签署记录用于审计。"""
    locked = TravelRequest.objects.select_for_update(of=("self",)).get(pk=req.pk)
    if locked.status not in {Status.APPROVED, Status.REPORTING, Status.CHANGING, Status.CANCELLED}:
        raise BusinessRuleError("只有差前通过、报告中或变更申请中的单据可以作废报告。")
    reason = (reason or "").strip()
    if not reason:
        raise BusinessRuleError("作废报告必须填写原因。")
    count = (
        Report.objects.filter(request=locked)
        .exclude(status=ReportStatus.VOID)
        .update(status=ReportStatus.VOID)
    )
    if count:
        ProcessLog.objects.create(
            request=locked,
            actor=actor,
            from_status=locked.status,
            kind="reports.void",
            reason=f"取消出差，作废 {count} 份报告。{reason}",
        )
        for report in Report.objects.filter(request=locked, status=ReportStatus.VOID):
            _record_event(report, actor, ReportEventKind.VOIDED, f"取消出差，报告作废。{reason}")
    req.refresh_from_db()
    return count


@transaction.atomic
def activate(req: TravelRequest) -> None:
    """兼容旧入口；新单据审批完成时已经自动开放报告。"""
    dispatch(req)


@transaction.atomic
def submit_report(report: Report, actor: User, content: dict, submit: bool = True) -> None:
    """本人填写报告，经表单白名单验证后保存或提交。"""
    locked_req = TravelRequest.objects.select_for_update().get(pk=report.request_id)
    locked = Report.objects.select_for_update().select_related("traveler__user").get(pk=report.pk)
    if not actor.is_authenticated or not actor.is_active or locked.traveler.user_id != actor.pk:
        raise PermissionDenied
    if locked.employee_code != actor.username:
        raise PermissionDenied
    if locked_req.status != Status.REPORTING:
        raise BusinessRuleError("报告尚未激活或单据已闭环。")
    if locked.status not in {ReportStatus.EDITING, ReportStatus.REVISION}:
        raise AlreadyHandled("报告已提交，不能重复修改。")
    form = ReportForm(content)
    if not form.is_valid():
        raise BusinessRuleError("请完整填写地点、报告事项和本人 EAS 差旅金额。")
    locked.eas_amount = form.cleaned_data["eas_amount"]
    locked.content = {key: value for key, value in form.cleaned_data.items() if key != "eas_amount"}
    if submit:
        locked.status = ReportStatus.SUBMITTED
        locked.submitted_at = timezone.now()
        locked.revision += 1
        _record_event(locked, actor, ReportEventKind.SUBMITTED)
    else:
        _record_event(locked, actor, ReportEventKind.DRAFT_SAVED)
    locked.save()
    if submit:
        notify(
            [user.pk for user in cost_leaders_of(locked_req.cost_department)],
            "reports.submitted",
            locked_req,
            "有出差报告待签署。",
        )
    report.refresh_from_db()


@transaction.atomic
def withdraw_report(report: Report, actor: User) -> None:
    """本人在领导签署或驳回前撤回提交，保留原报告和操作记录。"""
    req = TravelRequest.objects.select_for_update().get(pk=report.request_id)
    locked = Report.objects.select_for_update().select_related("traveler__user").get(pk=report.pk)
    if (
        not actor.is_authenticated
        or not actor.is_active
        or locked.traveler.user_id != actor.pk
        or locked.employee_code != actor.username
    ):
        raise PermissionDenied
    if req.status != Status.REPORTING or locked.status != ReportStatus.SUBMITTED:
        raise AlreadyHandled("只有尚未被领导处理的本人报告可以撤回。")
    locked.status = ReportStatus.EDITING
    locked.submitted_at = None
    locked.save(update_fields=["status", "submitted_at"])
    _record_event(
        locked, actor, ReportEventKind.WITHDRAWN, "提交后、领导处理前撤回，可修改后重新提交。"
    )
    ProcessLog.objects.create(
        request=req,
        actor=actor,
        from_status=req.status,
        kind="reports.withdraw",
        reason=f"工号 {locked.employee_code} 撤回报告，待修改重提。",
    )
    report.refresh_from_db()


@transaction.atomic
def sign(report: Report, leader: User, comment: str) -> None:
    """任一部门领导逐份签署，最后一份完成时原子闭环。"""
    req = TravelRequest.objects.select_for_update().get(pk=report.request_id)
    locked = Report.objects.select_for_update().get(pk=report.pk)
    require_approval_actor(leader, req, Relation.COST_LEADER)
    if req.status != Status.REPORTING or locked.status != ReportStatus.SUBMITTED:
        raise AlreadyHandled("该报告已被处理或不在待签署状态。")
    if not comment.strip() or len(comment) > 5000:
        raise BusinessRuleError("请填写有效的签署意见。")
    ReportDecision.objects.create(
        report=locked, leader=leader, revision=locked.revision, approved=True, comment=comment
    )
    locked.status = ReportStatus.SIGNED
    locked.signed_by = leader
    locked.signed_at = timezone.now()
    locked.save(update_fields=["status", "signed_by", "signed_at"])
    _record_event(locked, leader, ReportEventKind.SIGNED, comment)
    notify([locked.traveler.user_id], "reports.signed", req, "本人出差报告已签署。")
    if all_signed(req):
        transition(req, Status.CLOSED, leader, "全部出差报告已逐份签署，单据闭环")
    report.refresh_from_db()


@transaction.atomic
def reject_report(report: Report, leader: User, reason: str) -> None:
    """驳回只影响本人这一份报告，其他份的签署保持不变。"""
    req = TravelRequest.objects.select_for_update().get(pk=report.request_id)
    locked = Report.objects.select_for_update().get(pk=report.pk)
    require_approval_actor(leader, req, Relation.COST_LEADER)
    if req.status != Status.REPORTING or locked.status != ReportStatus.SUBMITTED:
        raise AlreadyHandled("该报告已被处理。")
    if not reason.strip() or len(reason) > 5000:
        raise BusinessRuleError("驳回必须填写有效原因。")
    ReportDecision.objects.create(
        report=locked, leader=leader, revision=locked.revision, approved=False, comment=reason
    )
    locked.status = ReportStatus.REVISION
    locked.save(update_fields=["status"])
    _record_event(locked, leader, ReportEventKind.REJECTED, reason)
    notify([locked.traveler.user_id], "reports.rejected", req, "本人报告已驳回，请查看原因后修改。")
    report.refresh_from_db()


@transaction.atomic
def evaluate_and_sign(report: Report, leader: User, comment: str, assessment: str = "") -> None:
    """在同一事务内记录领导效果评估并签署。"""
    TravelRequest.objects.select_for_update().get(pk=report.request_id)
    locked = Report.objects.select_for_update().get(pk=report.pk)
    if len(assessment) > 5000:
        raise BusinessRuleError("效果评估过长。")
    sign(locked, leader, comment)
    locked.content = {**locked.content, "effect_assessment": assessment}
    locked.save(update_fields=["content"])
    report.refresh_from_db()

from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db.models import Count, Q, QuerySet, Sum
from django.urls import reverse
from django.utils import timezone

from apps.core.api import Section, Status, TravelRequest, User, sections_for

from .models import Report, ReportEventKind, ReportStatus

TZ = ZoneInfo("Asia/Shanghai")

CONTENT_KEYS = (
    "location",
    "eas_reimbursement_no",
    "source_unit",
    "matters",
    "effect_assessment",
)


def report_data(report: Report, with_events: bool = False) -> dict:
    """白名单序列化报告，不携带单据 ORM 对象及预算字段。"""
    req = report.request
    data = {
        "id": str(report.pk),
        "request_id": str(req.pk),
        "request_no": req.request_no,
        "employee_code": report.employee_code,
        "name": report.traveler.name,
        "department": report.traveler.user.department.name
        if report.traveler.user.department
        else "",
        "travel_type": req.travel_type.name,
        "starts_on": req.starts_on,
        "ends_on": req.ends_on,
        "status": report.status,
        "eas_amount": report.eas_amount,
        "status_label": report.get_status_display(),
        "badge_class": {
            ReportStatus.WAITING: "t-badge-neutral",
            ReportStatus.EDITING: "t-badge-info",
            ReportStatus.SUBMITTED: "t-badge-warn",
            ReportStatus.REVISION: "t-badge-danger",
            ReportStatus.SIGNED: "t-badge-ok",
            ReportStatus.VOID: "t-badge-neutral",
        }[report.status],
        "content": {key: report.content.get(key, "") for key in CONTENT_KEYS},
        "decisions": list(report.decisions.values("approved", "comment", "created_at")),
    }
    if with_events:
        data["events"] = [
            {
                "kind": event.kind,
                "kind_label": ReportEventKind(event.kind).label,
                "actor": event.actor.display_name if event.actor_id else "系统",
                "remark": event.remark,
                "created_at": event.created_at,
            }
            for event in report.events.all()
        ]
    return data


def own_reports(user: User) -> QuerySet[Report]:
    """仅查询当前有效账号的报告列表。"""
    if not user.is_authenticated or not user.is_active:
        return Report.objects.none()
    return (
        Report.objects.filter(traveler__user=user, employee_code=user.username)
        .select_related("request__travel_type", "request__initiator", "traveler__user__department")
        .prefetch_related("decisions")
    )


def signing_reports(user: User) -> QuerySet[Report]:
    """领导仅能查询其费用承担部门的待签署报告。"""
    if not user.is_authenticated or not user.is_active:
        return Report.objects.none()
    return (
        Report.objects.filter(status=ReportStatus.SUBMITTED, request__cost_department__leaders=user)
        .select_related("request__travel_type", "request__initiator", "traveler__user__department")
        .prefetch_related("decisions")
        .distinct()
    )


def all_signed(req: TravelRequest) -> bool:
    """当前人员清单全部持有已签署报告；已移除人员报告不参与闭环判定。"""
    current = set(req.travelers.filter(removed_at__isnull=True).values_list("pk", "employee_code"))
    if not current:
        return False
    signed = set(
        Report.objects.filter(request=req, status=ReportStatus.SIGNED).values_list(
            "traveler_id", "employee_code"
        )
    )
    return current.issubset(signed)


def eas_total_of(req: TravelRequest) -> Decimal:
    """单据全部有效报告的 EAS 差旅金额合计；作废报告不计，空值按 0。"""
    total = (
        Report.objects.filter(request=req)
        .exclude(status=ReportStatus.VOID)
        .aggregate(total=Sum("eas_amount"))["total"]
    )
    return (total or Decimal("0.00")).quantize(Decimal("0.01"))


def section_context(req: TravelRequest, user: User) -> dict:
    """先判 section，再查询允许的报告区块。"""
    sections = sections_for(user, req)
    result = {}
    if Section.REPORT_OWN in sections:
        result["report_own"] = [
            report_data(report) for report in own_reports(user).filter(request=req)
        ]
    if Section.REPORT_STATUS in sections:
        labels = dict(ReportStatus.choices)
        result["report_status"] = [
            {**row, "status_label": labels.get(row["status"], row["status"])}
            for row in Report.objects.filter(request=req, traveler__removed_at__isnull=True).values(
                "id", "employee_code", "status"
            )
        ]
    if Section.REPORT_CONTENT in sections:
        result["report_content"] = [
            report_data(report)
            for report in Report.objects.filter(request=req, traveler__removed_at__isnull=True)
            .select_related("request__travel_type", "traveler__user__department")
            .prefetch_related("decisions")
        ]
    return result


def report_progress(user: User | None = None) -> dict:
    """出差报告填报进度：全量累计统计应填报告份数与已签署份数。

    分母口径：报告行由出差审批书完成二级审批（费用审核 + 派差审批）后按出差人员清单
    派发，因此「报告行数」即「应完成报告数」；作废报告与已移除人员不计入。
    只统计申请单仍处于已通过 / 报告中 / 已闭环状态的报告。
    传入 `user` 时只统计该账号本人作为出差人员的报告，即本人已完成 ÷ 本人应完成。
    """
    reports = Report.objects.filter(
        request__status__in=(Status.APPROVED, Status.REPORTING, Status.CLOSED),
        traveler__removed_at__isnull=True,
    ).exclude(status=ReportStatus.VOID)
    if user is not None:
        reports = reports.filter(traveler__user=user, employee_code=user.username)
    # 关联多值关系可能产生重复行，用 distinct 聚合一次得到三个计数。
    aggregates = reports.aggregate(
        total=Count("id", distinct=True),
        signed=Count("id", filter=Q(status=ReportStatus.SIGNED), distinct=True),
        submitted=Count("id", filter=Q(status=ReportStatus.SUBMITTED), distinct=True),
    )
    total = aggregates["total"]
    signed = aggregates["signed"]
    submitted = aggregates["submitted"]
    return {
        "total": total,
        "signed": signed,
        "submitted": submitted,
        "pending": total - signed,
        "rate": round(signed / total * 100) if total else 0,
    }


def department_report_progress() -> list[dict]:
    """按出差人员账号所属部门统计报告应完成 / 已完成份数（全量累计）。

    分母口径与 ``report_progress`` 一致：报告行由二级审批通过后按出差人员清单派发，
    报告行数即应完成数；作废报告与已移除人员不计入。
    返回 ``department_id`` 为出差人员账号所属部门，未维护部门的记录也一并返回，
    由调用方归并到预算统计部门。
    """
    rows = (
        Report.objects.filter(
            request__status__in=(Status.APPROVED, Status.REPORTING, Status.CLOSED),
            traveler__removed_at__isnull=True,
        )
        .exclude(status=ReportStatus.VOID)
        .values("traveler__user__department_id")
        .annotate(
            total=Count("id", distinct=True),
            signed=Count("id", filter=Q(status=ReportStatus.SIGNED), distinct=True),
        )
    )
    return [
        {
            "department_id": row["traveler__user__department_id"],
            "total": row["total"],
            "signed": row["signed"],
        }
        for row in rows
    ]


def eas_report_rows(request_ids) -> list[dict]:
    """按 EAS 金额做部门与项目统计的白名单行。

    只返回已填写 EAS 差旅金额、且未作废、出差人员未被移除的报告；
    部门主键由调用方沿 parent 链归并到预算统计部门。
    """
    if not request_ids:
        return []
    rows = (
        Report.objects.filter(
            request_id__in=request_ids,
            eas_amount__isnull=False,
            traveler__removed_at__isnull=True,
        )
        .exclude(status=ReportStatus.VOID)
        .values(
            "request_id",
            "traveler__user__department_id",
            "request__project_no",
            "request__project_name",
            "eas_amount",
        )
    )
    return [
        {
            "request_id": str(row["request_id"]),
            "department_id": row["traveler__user__department_id"],
            "project_no": row["request__project_no"] or "",
            "project_name": row["request__project_name"] or "",
            "eas_amount": row["eas_amount"] or Decimal("0.00"),
        }
        for row in rows
    ]


def filled_in_month(month: date | None = None) -> int:
    """统计某月完成填报（提交过报告内容）的报告份数。

    以报告 ``submitted_at`` 落在该自然月为准，排除作废报告与已移除的出差人员，
    与出差申请单的「本月已填数量」口径保持对称。
    """
    today = timezone.localdate()
    month = month or date(today.year, today.month, 1)
    start = datetime(month.year, month.month, 1, tzinfo=TZ)
    if month.month == 12:
        end = datetime(month.year + 1, 1, 1, tzinfo=TZ)
    else:
        end = datetime(month.year, month.month + 1, 1, tzinfo=TZ)
    return (
        Report.objects.filter(
            submitted_at__gte=start,
            submitted_at__lt=end,
            traveler__removed_at__isnull=True,
        )
        .exclude(status=ReportStatus.VOID)
        .values("id")
        .distinct()
        .count()
    )


def management_reports(filters: dict | None = None) -> QuerySet[Report]:
    """管理端全量报告查询：不按当前用户过滤，仅应用页面筛选条件。

    筛选口径：出差开始日期区间、费用承担部门、项目名称、项目号、所属申请单，
    除申请单外均作用于报告关联的出差申请。
    """
    filters = filters or {}
    queryset = (
        Report.objects.select_related(
            "request__travel_type",
            "request__initiator_department",
            "request__cost_department",
            "traveler__user__department",
            "signed_by",
        )
        .prefetch_related("decisions__leader")
        .order_by("-created_at")
    )
    if filters.get("request_id"):
        queryset = queryset.filter(request_id=filters["request_id"])
    if filters.get("date_from"):
        queryset = queryset.filter(request__starts_on__gte=filters["date_from"])
    if filters.get("date_to"):
        queryset = queryset.filter(request__starts_on__lte=filters["date_to"])
    if filters.get("department_id"):
        queryset = queryset.filter(request__cost_department_id=filters["department_id"])
    if filters.get("project_name"):
        queryset = queryset.filter(request__project_name__icontains=filters["project_name"])
    if filters.get("project_no"):
        queryset = queryset.filter(request__project_no__icontains=filters["project_no"])
    return queryset


def management_report_rows(filters: dict | None = None) -> list[dict]:
    """管理端报告列表、详情与导出共用的白名单行数据。"""
    rows = []
    for report in management_reports(filters):
        req = report.request
        rows.append(
            {
                "id": str(report.pk),
                "request_id": str(req.pk),
                "request_no": req.request_no,
                "employee_code": report.employee_code,
                "name": report.traveler.name,
                "department": report.traveler.user.department.name
                if report.traveler.user.department
                else "",
                "travel_type": req.travel_type.name,
                "project_name": req.project_name,
                "project_no": req.project_no,
                "starts_on": req.starts_on,
                "ends_on": req.ends_on,
                "status": report.status,
                "status_label": report.get_status_display(),
                "eas_amount": report.eas_amount,
                "submitted_at": report.submitted_at,
                "signed_at": report.signed_at,
                "signed_by": str(report.signed_by) if report.signed_by_id else "",
                "content": {key: report.content.get(key, "") for key in CONTENT_KEYS},
                "decisions": [
                    {
                        "leader": str(decision.leader),
                        "approved": decision.approved,
                        "comment": decision.comment,
                        "created_at": decision.created_at,
                    }
                    for decision in report.decisions.all()
                ],
            }
        )
    return rows


def pending_tasks_for(user: User) -> list:
    """合并本人报告和领导签署待办，不暴露其他人的报告内容。

    `kind` 区分填写（report）与签署（approve），供工作台按两类展示：
    填写展示日期 + 项目名称，签署展示日期 + 出差牵头人。
    """
    tasks = []
    if not user.is_authenticated or not user.is_active:
        return tasks
    for report in own_reports(user).filter(
        status__in=[ReportStatus.EDITING, ReportStatus.REVISION]
    ):
        req = report.request
        tasks.append(
            {
                "kind": "report",
                "label": "待我填写报告",
                "date": req.starts_on,
                "title": req.project_name or req.request_no or "出差任务",
                "url": reverse("reports:detail", args=[report.pk]),
            }
        )
    for report in signing_reports(user):
        req = report.request
        tasks.append(
            {
                "kind": "approve",
                "label": "待我审批",
                "date": req.starts_on,
                "title": req.initiator.display_name or req.initiator.username,
                "url": reverse("reports:detail", args=[report.pk]),
            }
        )
    return tasks

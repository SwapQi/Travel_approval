"""一次性导入 data-1.xlsx / data-2.xlsx：按 85% / 10% / 5% 生成三种审批结局。

每个文件按行数取约 85% 走完整闭环、10% 费用审核驳回、5% 派差审批驳回：
- 闭环：提交 → 费用审核通过 → 派差审批通过 → 出差报告 → 领导签署「无意见」→ 单据闭环；
- 费用驳回：提交 → 费用审核驳回，流程终止；
- 派差驳回：提交 → 费用审核通过 → 派差审批驳回，流程终止。

时间节点与既有导入规则保持一致：
- 申请提交时间 = 出发日期前一天 09:00；
- 费用审核、派差审批依次在提交当天完成；
- 出差报告提交时间 = 返程日期后第 5 天 10:00，领导签署在提交后 2 小时。

人员、出差类型、审核员或领导在系统内找不到时直接剔除该行并计入统计。
真实姓名与金额只从 Excel 读取，不写入代码常量。

用法（仓库根目录）：

    set -a && source .env && set +a && \
    env -u LD_LIBRARY_PATH -u LD_PRELOAD .venv/bin/python scripts/import_data_1_2.py
"""

import os
import random
import sys
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402
import openpyxl  # noqa: E402

django.setup()

from django.db import transaction  # noqa: E402
from django.utils import timezone  # noqa: E402

from apps.core.api import Status, checkers_of  # noqa: E402
from apps.core.models import (  # noqa: E402
    City,
    CostApproval,
    Itinerary,
    Notification,
    ProcessLog,
    Traveler,
    TravelRequest,
    TravelType,
    User,
)
from apps.core.services import approve_cost, reject_cost  # noqa: E402
from apps.reports.models import Report, ReportDecision, ReportEvent  # noqa: E402
from apps.reports.services import sign as sign_report  # noqa: E402
from apps.reports.services import submit_report  # noqa: E402
from apps.travel.models import ApprovalLog, CheckTask  # noqa: E402
from apps.travel.services import approve as approve_dispatch  # noqa: E402
from apps.travel.services import reject as reject_dispatch  # noqa: E402
from apps.travel.services import submit as submit_request  # noqa: E402

TZ = ZoneInfo("Asia/Shanghai")
RANDOM_SEED = 20261205

# 每个文件的列位置固定，避免按表头名称匹配时受换行或空格影响。
SPECS = [
    {
        "label": "data-1",
        "path": Path("/home/ta/data-1.xlsx"),
        "reason": 0,
        "type": 1,
        "name": 2,
        "project_no": 3,
        "project_name": 4,
        "starts_on": 5,
        "ends_on": 6,
        "report": 9,
        "city": 10,
        "traffic_fee": 11,
        "eas_amount": 12,
        "eas_no": 13,
        "traveler_column": False,
    },
    {
        "label": "data-2",
        "path": Path("/home/ta/data-2.xlsx"),
        "reason": 0,
        "type": 5,
        "name": 2,
        "project_no": 3,
        "project_name": 4,
        "starts_on": 6,
        "ends_on": 7,
        "report": 10,
        "city": 11,
        "traffic_fee": 12,
        "eas_amount": 13,
        "eas_no": 14,
        "traveler_column": True,
    },
]

# 中文出差类型/费用类型 → 系统五类固定编码。
TYPE_MAP = {
    "维保服务差旅": "MAINT_SERVICE",
    "维保项目": "MAINT_SERVICE",
    "国内其他出差": "RND_TECH",
    "研发部门": "RND_TECH",
    "科研项目": "SCI_PROJECT",
    "一般差旅": "PROCESS_MFG",
    "制造部门": "PROCESS_MFG",
    "工艺制造": "PROCESS_MFG",
    "管理部门": "BIZ_MGMT",
    "经营管理": "BIZ_MGMT",
}

COST_REJECT_REASON = "费用标准超标，本次出差不予通过。"
DISPATCH_REJECT_REASON = "出差计划与部门工作安排冲突，本次出差不予通过。"


class _Abort(Exception):
    """当前行无法生成预期结局，抛出后整体回滚并计入剔除。"""


def _as_date(value) -> date:
    """Excel 日期单元格可能为 datetime，统一转为 date。"""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return datetime.strptime(value.strip()[:10], "%Y-%m-%d").date()
    raise ValueError(f"无法识别的日期：{value!r}")


def _as_decimal(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))


def _clean_text(value, limit: int) -> str:
    """清理 Excel 文本中的不间断空格并截断到字段长度。"""
    if value is None:
        return ""
    return str(value).replace("\xa0", " ").strip()[:limit]


def at(day: date, hour: int, minute: int = 0) -> datetime:
    """把日期与时刻组合成上海时区的 aware datetime。"""
    return datetime.combine(day, time(hour, minute), tzinfo=TZ)


def load_records(spec) -> list[dict]:
    """读取单个文件的 Sheet1，返回待处理记录。"""
    workbook = openpyxl.load_workbook(spec["path"], data_only=True)
    records = []
    for row in workbook["Sheet1"].iter_rows(min_row=2, values_only=True):
        if not row or row[0] is None:
            continue
        records.append(
            {
                "reason": _clean_text(row[spec["reason"]], 10000),
                "type_name": _clean_text(row[spec["type"]], 40),
                "name": _clean_text(row[spec["name"]], 100),
                "project_no": _clean_text(row[spec["project_no"]], 100),
                "project_name": _clean_text(row[spec["project_name"]], 200),
                "starts_on": _as_date(row[spec["starts_on"]]),
                "ends_on": _as_date(row[spec["ends_on"]]),
                "report": _clean_text(row[spec["report"]], 10000),
                "city": _clean_text(row[spec["city"]], 100),
                "traffic_fee": _as_decimal(row[spec["traffic_fee"]]),
                "eas_amount": _as_decimal(row[spec["eas_amount"]]),
                "eas_no": _clean_text(row[spec["eas_no"]], 100),
                "label": spec["label"],
            }
        )
    return records


def user_by_name(name: str) -> User | None:
    """按中文姓名反查唯一有效账号；重名或找不到时返回 None。"""
    users = list(User.objects.filter(display_name=name, is_active=True)[:2])
    return users[0] if len(users) == 1 else None


def pick_checker(req: TravelRequest, excluded: set[int]) -> User:
    """从费用审核员集合中取一名可审批且非本人/非出差人员的账号。"""
    candidates = sorted(checkers_of(req.travel_type), key=lambda item: item.pk)
    for candidate in candidates:
        if candidate.pk not in excluded and candidate.is_active:
            return candidate
    raise RuntimeError("找不到可用费用审核员")


def pick_leader(req: TravelRequest, excluded: set[int]) -> User:
    """从费用承担部门领导集合中取一名可签署且非本人/非出差人员的账号。"""
    candidates = req.cost_department.leaders.filter(is_active=True).order_by("pk")
    for candidate in candidates:
        if candidate.pk not in excluded:
            return candidate
    raise RuntimeError("找不到可用费用承担部门领导")


def report_content(record: dict, req: TravelRequest) -> dict:
    """按 Excel 的出差报告与 EAS 金额生成一份简单报告。"""
    amount = record["eas_amount"]
    if amount < Decimal("0.01"):
        amount = record["traffic_fee"] if record["traffic_fee"] > 0 else Decimal("1.00")
    return {
        "location": record["city"] or "出差地",
        "eas_reimbursement_no": record["eas_no"],
        "source_unit": record["project_name"][:200],
        "matters": record["report"] or record["reason"] or req.project_name or "完成出差任务",
        "eas_amount": amount,
    }


def create_request(record: dict, kind: str) -> TravelRequest:
    """建单并走完对应审批分支；无法达到预期终态时抛 _Abort 整体回滚。"""
    initiator = user_by_name(record["name"])
    if initiator is None:
        raise _Abort("人员重名或不存在")
    code = TYPE_MAP.get(record["type_name"])
    if code is None:
        raise _Abort("出差类型无法映射")
    travel_type = TravelType.objects.filter(code=code, active=True).first()
    if travel_type is None:
        raise _Abort("出差类型未配置")
    # data-1 没有出差人员列，由申请人本人出差；data-2 的出差人员即本行姓名。
    travelers = [initiator]

    with transaction.atomic():
        trip_city = City.objects.get_or_create(name=record["city"] or "出差地")[0]
        req = TravelRequest(
            initiator=initiator,
            initiator_department=initiator.department,
            contact_name=initiator.display_name or initiator.username,
            contact_phone="",
            travel_type=travel_type,
            starts_on=record["starts_on"],
            ends_on=record["ends_on"],
            departure_city=trip_city,
            project_name=record["project_name"],
            project_no=record["project_no"],
            task_source=record["project_name"][:200],
            objectives=record["reason"],
            traffic_fee=record["traffic_fee"],
            status=Status.DRAFT,
        )
        req.save()
        Itinerary.objects.create(
            request=req,
            starts_on=record["starts_on"],
            ends_on=record["ends_on"],
            from_city=trip_city,
            to_city=trip_city,
            task=record["report"] or record["reason"],
        )
        for traveler in travelers:
            Traveler.objects.create(
                request=req,
                user=traveler,
                employee_code=traveler.username,
                name=traveler.display_name or traveler.username,
                assignment=record["reason"][:200],
            )

        excluded = {traveler.pk for traveler in travelers}
        checker = pick_checker(req, excluded)
        submit_request(req, initiator)
        req.refresh_from_db()

        if kind == "cost_reject":
            reject_cost(req, checker, COST_REJECT_REASON)
            req.refresh_from_db()
            if req.status != Status.REVISION:
                raise _Abort("费用驳回后状态异常")
            return req

        approve_cost(req, checker, "无意见")
        req.refresh_from_db()

        if kind == "dispatch_reject":
            # 费用承担部门与申请部门领导有交集时系统自动跳过派差审批，无法产生驳回。
            if req.status != Status.PENDING_APPROVAL:
                raise _Abort("派差审批被自动跳过，无法驳回")
            leader = pick_leader(req, excluded)
            reject_dispatch(req, leader, DISPATCH_REJECT_REASON)
            req.refresh_from_db()
            if req.status != Status.REVISION:
                raise _Abort("派差驳回后状态异常")
            return req

        if req.status == Status.PENDING_APPROVAL:
            leader = pick_leader(req, excluded)
            approve_dispatch(req, leader, comment="无意见")
            req.refresh_from_db()
        if req.status != Status.REPORTING:
            raise _Abort("派差审批未进入报告阶段")

        leader = pick_leader(req, excluded)
        content = report_content(record, req)
        reports = list(Report.objects.filter(request=req).select_related("traveler__user"))
        if not reports:
            raise _Abort("未派发到出差报告")
        for report in reports:
            submit_report(report, report.traveler.user, dict(content), submit=True)
        for report in reports:
            report.refresh_from_db()
            sign_report(report, leader, "无意见")
        req.refresh_from_db()
        if req.status != Status.CLOSED:
            raise _Abort("报告签署后未闭环")
        return req


def assign_notifications(req: TravelRequest, times: dict[str, datetime]) -> None:
    """同一种通知按原顺序循环套用时间，保证多份报告时仍有先后。"""
    for kind, moments in times.items():
        if not moments:
            continue
        items = list(
            Notification.objects.filter(request=req, kind=kind).order_by("created_at", "id")
        )
        for index, notification in enumerate(items):
            Notification.objects.filter(pk=notification.pk).update(
                created_at=moments[index % len(moments)]
            )


def retime(req: TravelRequest, kind: str) -> None:
    """按行程日期重排申请、审批、报告与通知的时间节点。"""
    submitted_at = at(req.starts_on - timedelta(days=1), 9)
    created_at = submitted_at - timedelta(hours=2)
    cost_at = submitted_at + timedelta(hours=2)
    dispatch_at = submitted_at + timedelta(hours=4)
    reporting_at = dispatch_at + timedelta(minutes=5)
    revision_at = None
    if kind == "cost_reject":
        revision_at = cost_at
    elif kind == "dispatch_reject":
        revision_at = dispatch_at

    now = timezone.now()
    plans = []
    for index, report in enumerate(req.reports.order_by("employee_code", "pk")):
        dispatched = dispatch_at + timedelta(minutes=index * 2)
        submitted = at(req.ends_on + timedelta(days=5), 10, index * 10)
        signed = submitted + timedelta(hours=2, minutes=index * 10)
        if submitted > now:
            submitted = now - timedelta(hours=3)
            signed = now - timedelta(hours=2)
        plans.append((report, dispatched, submitted, signed))
    closed_at = max((plan[3] for plan in plans), default=None)

    with transaction.atomic():
        log_times = {
            "PENDING_COST_APPROVAL": submitted_at,
            "PENDING_APPROVAL": cost_at,
            "APPROVED": dispatch_at,
            "REPORTING": reporting_at,
            "REVISION": revision_at,
            "CLOSED": closed_at,
        }
        for log in req.logs.all():
            moment = log_times.get(log.to_status)
            if moment is not None:
                ProcessLog.objects.filter(pk=log.pk).update(created_at=moment)

        fields = {
            "created_at": created_at,
            "submitted_at": submitted_at,
            "updated_at": revision_at or closed_at or reporting_at,
        }
        if closed_at is not None:
            fields["closed_at"] = closed_at
        TravelRequest.objects.filter(pk=req.pk).update(**fields)

        CheckTask.objects.filter(request=req).update(created_at=submitted_at)
        CostApproval.objects.filter(request=req).update(
            created_at=revision_at if kind == "cost_reject" else cost_at
        )
        ApprovalLog.objects.filter(request=req).update(
            created_at=dispatch_at if kind == "pass" else revision_at
        )

        for report, dispatched, submitted, signed in plans:
            Report.objects.filter(pk=report.pk).update(
                created_at=dispatched,
                submitted_at=submitted,
                signed_at=signed,
            )
            ReportDecision.objects.filter(report=report).update(created_at=signed)
            event_times = {
                "dispatched": dispatched,
                "redispatched": dispatched,
                "submitted": submitted,
                "signed": signed,
            }
            for event in report.events.all():
                moment = event_times.get(event.kind)
                if moment is not None:
                    ReportEvent.objects.filter(pk=event.pk).update(created_at=moment)

        assign_notifications(
            req,
            {
                "reports.dispatched": [plan[1] for plan in plans],
                "reports.submitted": [plan[2] for plan in plans],
                "reports.signed": [plan[3] for plan in plans],
                "core.cost_rejected": [revision_at] if revision_at else [],
            },
        )


def plan_kinds(records: list[dict], seed: int) -> None:
    """按行数分配 85% 闭环 / 10% 费用驳回 / 剩余派差驳回。"""
    random.Random(seed).shuffle(records)
    total = len(records)
    pass_count = round(total * 0.85)
    cost_count = round(total * 0.10)
    for index, record in enumerate(records):
        if index < pass_count:
            record["kind"] = "pass"
        elif index < pass_count + cost_count:
            record["kind"] = "cost_reject"
        else:
            record["kind"] = "dispatch_reject"


def main() -> int:
    if TravelRequest.objects.exists():
        print("检测到已有出差单据，请先执行 scripts/reset_test_data.py --confirm CLEAR 再导入。")
        return 1

    summary = {"pass": 0, "cost_reject": 0, "dispatch_reject": 0}
    skipped = []
    for spec in SPECS:
        records = load_records(spec)
        plan_kinds(records, RANDOM_SEED + len(records))
        print(f"{spec['label']}：读取 {len(records)} 行")
        for record in records:
            try:
                req = create_request(record, record["kind"])
            except _Abort as exc:
                skipped.append((spec["label"], record["name"], record["type_name"], str(exc)))
                continue
            retime(req, record["kind"])
            summary[record["kind"]] += 1
            print(
                f"  {req.request_no} {record['kind']:<15} {record['name']} "
                f"{record['type_name']} {record['starts_on']}~{record['ends_on']}"
            )

    print("-" * 60)
    print(
        f"闭环：{summary['pass']} 张；费用驳回：{summary['cost_reject']} 张；派差驳回：{summary['dispatch_reject']} 张"
    )
    if skipped:
        print(f"剔除 {len(skipped)} 行：")
        for label, name, type_name, reason in skipped:
            print(f"  {label} {name} {type_name} —— {reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

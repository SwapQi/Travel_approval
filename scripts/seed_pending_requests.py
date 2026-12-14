"""生成 10 张「已过两级审批、报告待填写」的演示单据。

覆盖范围（人员与审核员均按部门子树程序化选取，不写死姓名）：

- 经营管理部 3 人：9 月、10 月分别出差成都、北京、长沙招生；仅其中 1 人已提交出差报告；
- 项目管理部 3 人、维保技术中心 2 人、工艺质量部 2 人：完成费用审核与派差审批，未填写报告。

所有单据停在「报告中（REPORTING）」：未被提交的报告保持待填写，1 份已提交报告等待领导签署。
时间节点按「出发前一天提交、当天完成两级审批、返程后第 5 天提交报告」回填。

用法（仓库根目录）：

    set -a && source .env && set +a && \
    env -u LD_LIBRARY_PATH -u LD_PRELOAD .venv/bin/python scripts/seed_pending_requests.py --confirm APPLY

重复运行会自动跳过已存在的同一人同日期的单据。
"""

import argparse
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

django.setup()

from django.db import transaction  # noqa: E402

from apps.budget.api import estimate  # noqa: E402
from apps.core.api import Status, checkers_of  # noqa: E402
from apps.core.models import (  # noqa: E402
    City,
    CostApproval,
    Department,
    Itinerary,
    Notification,
    ProcessLog,
    Traveler,
    TravelRequest,
    TravelType,
    User,
)
from apps.core.services import approve_cost  # noqa: E402
from apps.reports.models import Report, ReportEvent, ReportStatus  # noqa: E402
from apps.reports.services import submit_report  # noqa: E402
from apps.travel.models import ApprovalLog  # noqa: E402
from apps.travel.services import approve as approve_dispatch  # noqa: E402
from apps.travel.services import submit as submit_request  # noqa: E402

TZ = ZoneInfo("Asia/Shanghai")
RANDOM_SEED = 20261205
FLOAT_RANGE = Decimal("300.00")

# 每张单据的行程安排：部门根、出差类型、城市、起止日期、事由、是否已写报告。
TRIPS = [
    {
        "dept": "经营管理部",
        "type": "BIZ_MGMT",
        "city": "成都",
        "starts_on": date(2026, 9, 7),
        "ends_on": date(2026, 9, 11),
        "objectives": "赴成都开展秋季招生宣讲与学生走访。",
        "report": True,
    },
    {
        "dept": "经营管理部",
        "type": "BIZ_MGMT",
        "city": "北京",
        "starts_on": date(2026, 9, 21),
        "ends_on": date(2026, 9, 25),
        "objectives": "赴北京开展秋季招生宣讲与院校对接。",
        "report": False,
    },
    {
        "dept": "经营管理部",
        "type": "BIZ_MGMT",
        "city": "长沙",
        "starts_on": date(2026, 10, 12),
        "ends_on": date(2026, 10, 16),
        "objectives": "赴长沙开展秋季招生宣讲与学生走访。",
        "report": False,
    },
    {
        "dept": "项目管理部",
        "type": "MAINT_SERVICE",
        "city": "上海",
        "starts_on": date(2026, 9, 14),
        "ends_on": date(2026, 9, 18),
        "objectives": "赴上海项目现场开展维保实施支持。",
        "report": False,
    },
    {
        "dept": "项目管理部",
        "type": "MAINT_SERVICE",
        "city": "武汉",
        "starts_on": date(2026, 9, 21),
        "ends_on": date(2026, 9, 25),
        "objectives": "赴武汉项目现场开展进度协调与验收准备。",
        "report": False,
    },
    {
        "dept": "项目管理部",
        "type": "MAINT_SERVICE",
        "city": "西安",
        "starts_on": date(2026, 10, 19),
        "ends_on": date(2026, 10, 23),
        "objectives": "赴西安项目现场处理设备整改事项。",
        "report": False,
    },
    {
        "dept": "维保技术中心",
        "type": "RND_TECH",
        "city": "杭州",
        "starts_on": date(2026, 9, 9),
        "ends_on": date(2026, 9, 12),
        "objectives": "赴杭州开展样机联调与现场测试。",
        "report": False,
    },
    {
        "dept": "维保技术中心",
        "type": "RND_TECH",
        "city": "广州",
        "starts_on": date(2026, 10, 14),
        "ends_on": date(2026, 10, 17),
        "objectives": "赴广州开展技术方案交流与数据采集。",
        "report": False,
    },
    {
        "dept": "工艺质量部",
        "type": "PROCESS_MFG",
        "city": "南京",
        "starts_on": date(2026, 9, 16),
        "ends_on": date(2026, 9, 19),
        "objectives": "赴南京开展生产工艺与质量巡检。",
        "report": False,
    },
    {
        "dept": "工艺质量部",
        "type": "PROCESS_MFG",
        "city": "郑州",
        "starts_on": date(2026, 10, 21),
        "ends_on": date(2026, 10, 24),
        "objectives": "赴郑州开展供应商工艺质量审核。",
        "report": False,
    },
]


class _Abort(Exception):
    """当前单据无法按预期生成，抛出后整体回滚该单。"""


def at(day: date, hour: int, minute: int = 0) -> datetime:
    """把日期与时刻组合成上海时区的 aware datetime。"""
    return datetime.combine(day, time(hour, minute), tzinfo=TZ)


def subtree(root: Department) -> list[Department]:
    """返回部门根的整棵子树（含自身）。"""
    nodes = list(Department.objects.all())
    children: dict[int, list[Department]] = {}
    for node in nodes:
        children.setdefault(node.parent_id, []).append(node)
    result = [root]
    stack = [root]
    while stack:
        current = stack.pop()
        for child in children.get(current.pk, []):
            result.append(child)
            stack.append(child)
    return result


def pick_travelers(travel_type: TravelType, root: Department) -> list[User]:
    """返回部门子级部门中可填报的人员，排除领导与本公司审核员，保证两级审批可执行。"""
    sub_ids = [item.pk for item in subtree(root) if item.pk != root.pk]
    return list(
        User.objects.filter(department_id__in=sub_ids, is_active=True, eligible_traveler=True)
        .exclude(led_departments__isnull=False)
        .exclude(checked_types=travel_type)
        .order_by("pk")
    )


def pick_checker(req: TravelRequest, excluded: set[int]) -> User:
    """从类型审核员集合中取一名可审批且非出差人员的账号。"""
    for candidate in sorted(checkers_of(req.travel_type), key=lambda item: item.pk):
        if candidate.pk not in excluded and candidate.is_active:
            return candidate
    raise _Abort("找不到可用费用审核员")


def pick_leader(req: TravelRequest, excluded: set[int]) -> User:
    """从费用承担部门领导中取一名非出差人员的账号。"""
    for candidate in req.cost_department.leaders.filter(is_active=True).order_by("pk"):
        if candidate.pk not in excluded:
            return candidate
    raise _Abort("找不到可用费用承担部门领导")


def create_trip(trip: dict, traveler: User) -> TravelRequest:
    """为一名出差人员建单并完成两级审批，必要时提交出差报告。"""
    travel_type = TravelType.objects.filter(code=trip["type"], active=True).first()
    if travel_type is None:
        raise _Abort(f"出差类型 {trip['type']} 未配置")
    if TravelRequest.objects.filter(
        initiator=traveler,
        travel_type=travel_type,
        starts_on=trip["starts_on"],
    ).exists():
        raise _Abort("该行程已存在，跳过")

    with transaction.atomic():
        trip_city = City.objects.get_or_create(name=trip["city"])[0]
        req = TravelRequest(
            initiator=traveler,
            initiator_department=traveler.department,
            contact_name=traveler.display_name or traveler.username,
            contact_phone="",
            travel_type=travel_type,
            starts_on=trip["starts_on"],
            ends_on=trip["ends_on"],
            departure_city=trip_city,
            project_name=trip["objectives"][:200],
            project_no="",
            task_source=trip["objectives"][:200],
            objectives=trip["objectives"],
            plan="按计划完成现场任务并形成记录。",
            traffic_fee=Decimal("600.00"),
            status=Status.DRAFT,
        )
        req.save()
        Itinerary.objects.create(
            request=req,
            starts_on=trip["starts_on"],
            ends_on=trip["ends_on"],
            from_city=trip_city,
            to_city=trip_city,
            task=trip["objectives"],
        )
        Traveler.objects.create(
            request=req,
            user=traveler,
            employee_code=traveler.username,
            name=traveler.display_name or traveler.username,
            assignment=trip["objectives"][:200],
        )

        excluded = {traveler.pk}
        checker = pick_checker(req, excluded)
        submit_request(req, traveler)
        req.refresh_from_db()
        if req.status != Status.PENDING_COST_APPROVAL:
            raise _Abort("提交后未进入费用审批")

        approve_cost(req, checker, "无意见")
        req.refresh_from_db()
        if req.status == Status.PENDING_APPROVAL:
            leader = pick_leader(req, excluded)
            approve_dispatch(req, leader, "无意见")
            req.refresh_from_db()
        if req.status != Status.REPORTING:
            raise _Abort(f"两级审批后状态异常：{req.status}")

        if trip["report"]:
            submit_trip_report(req, traveler, trip)
        retime(req)
        return req


def submit_trip_report(req: TravelRequest, traveler: User, trip: dict) -> None:
    """由出差人员提交本人报告，EAS 金额取审批表预算 ± 300 元。"""
    report = Report.objects.filter(request=req, traveler__user=traveler).first()
    if report is None:
        raise _Abort("未找到本人报告")
    rng = random.Random(RANDOM_SEED + req.pk.int % 10000)
    offset = Decimal(str(rng.uniform(-float(FLOAT_RANGE), float(FLOAT_RANGE)))).quantize(
        Decimal("0.01")
    )
    amount = max(Decimal("0.01"), (estimate(req) + offset).quantize(Decimal("0.01")))
    submit_report(
        report,
        traveler,
        {
            "location": trip["city"],
            "eas_reimbursement_no": "",
            "source_unit": req.project_name,
            "matters": trip["objectives"],
            "eas_amount": amount,
        },
        submit=True,
    )


def retime(req: TravelRequest) -> None:
    """回填申请、两级审批与报告的时间节点，使其符合行程先后顺序。"""
    submitted_at = at(req.starts_on - timedelta(days=1), 9)
    created_at = submitted_at - timedelta(hours=2)
    cost_at = submitted_at + timedelta(hours=2)
    dispatch_at = submitted_at + timedelta(hours=4)
    reporting_at = dispatch_at + timedelta(minutes=5)

    log_times = {
        Status.PENDING_COST_APPROVAL: submitted_at,
        Status.PENDING_APPROVAL: cost_at,
        Status.APPROVED: dispatch_at,
        Status.REPORTING: reporting_at,
    }
    for log in req.logs.all():
        moment = log_times.get(log.to_status)
        if moment is not None:
            ProcessLog.objects.filter(pk=log.pk).update(created_at=moment)

    TravelRequest.objects.filter(pk=req.pk).update(
        created_at=created_at, submitted_at=submitted_at, updated_at=reporting_at
    )
    req.created_at = created_at
    req.submitted_at = submitted_at

    from apps.travel.models import CheckTask  # 局部导入避免顶部循环依赖

    CheckTask.objects.filter(request=req).update(created_at=submitted_at)
    CostApproval.objects.filter(request=req).update(created_at=cost_at)
    ApprovalLog.objects.filter(request=req).update(created_at=dispatch_at)

    for report in req.reports.all():
        submitted = at(req.ends_on + timedelta(days=5), 10)
        fields = {"created_at": reporting_at}
        event_times = {"dispatched": reporting_at, "redispatched": reporting_at}
        if report.status == ReportStatus.SUBMITTED:
            fields["submitted_at"] = submitted
            event_times["submitted"] = submitted
        Report.objects.filter(pk=report.pk).update(**fields)
        for event in report.events.all():
            moment = event_times.get(event.kind)
            if moment is not None:
                ReportEvent.objects.filter(pk=event.pk).update(created_at=moment)
        report.created_at = reporting_at

    for notification in Notification.objects.filter(request=req):
        moment = reporting_at if notification.kind.startswith("reports.") else submitted_at
        Notification.objects.filter(pk=notification.pk).update(created_at=moment)


def main() -> int:
    parser = argparse.ArgumentParser(description="生成已完成两级审批、待填写报告的演示单据。")
    parser.add_argument("--confirm", help="必须为 APPLY 才会写入数据库")
    args = parser.parse_args()

    if args.confirm != "APPLY":
        print(f"预览：将按行程生成 {len(TRIPS)} 张待填写报告的单据。")
        print("确认执行请追加 --confirm APPLY。")
        return 1

    roots = {
        item.name: item for item in Department.objects.filter(budget_scope=True).order_by("pk")
    }
    used: set[int] = set()
    created = 0
    skipped = []
    with transaction.atomic():
        for trip in TRIPS:
            root = roots.get(trip["dept"])
            if root is None:
                skipped.append((trip["dept"], trip["city"], "部门不存在"))
                continue
            travel_type = TravelType.objects.filter(code=trip["type"], active=True).first()
            if travel_type is None:
                skipped.append((trip["dept"], trip["city"], "出差类型未配置"))
                continue
            candidates = pick_travelers(travel_type, root)
            traveler = next((item for item in candidates if item.pk not in used), None)
            if traveler is None:
                skipped.append((trip["dept"], trip["city"], "无可用出差人员"))
                continue
            try:
                req = create_trip(trip, traveler)
            except _Abort as exc:
                skipped.append((trip["dept"], trip["city"], str(exc)))
                used.add(traveler.pk)
                continue
            used.add(traveler.pk)
            created += 1
            print(
                f"{req.request_no} {trip['dept']} {traveler.display_name or traveler.username} "
                f"{trip['city']} {trip['starts_on']}~{trip['ends_on']} "
                f"{'已提交报告' if trip['report'] else '报告待填写'}"
            )

    print("-" * 60)
    print(f"生成单据：{created} 张")
    if skipped:
        print(f"跳过 {len(skipped)} 项：")
        for dept, city, reason in skipped:
            print(f"  {dept} {city} —— {reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

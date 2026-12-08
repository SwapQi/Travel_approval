"""按行程日期重排 data_input.xlsx 导入单据的时间节点。

规则：
- 申请单提交时间 = 行程「到达日期」（单据 starts_on）前一天 09:00；
- 费用审核、派差审批在提交当天依次完成，且在出发之前；
- 出差报告提交时间 = 行程「离开日期」（单据 ends_on）之后第 5 天 10:00；
- 领导签署在报告提交之后，最后一份签署时间即单据闭环时间。

只调整时间字段，不改单据内容、状态与金额。脚本可重复执行。
用法（仓库根目录）：

    set -a && source .env && set +a && \
    env -u LD_LIBRARY_PATH -u LD_PRELOAD .venv/bin/python scripts/adjust_import_timestamps.py
"""

import os
import sys
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.db import transaction  # noqa: E402

from apps.core.models import (  # noqa: E402
    CostApproval,
    Notification,
    ProcessLog,
    TravelRequest,
)
from apps.reports.models import Report, ReportDecision, ReportEvent  # noqa: E402
from apps.travel.models import ApprovalLog, CheckTask  # noqa: E402

TZ = ZoneInfo("Asia/Shanghai")


def at(day, hour: int, minute: int = 0) -> datetime:
    """把日期与时刻组合成上海时区的 aware datetime。"""
    return datetime.combine(day, time(hour, minute), tzinfo=TZ)


def report_times(req: TravelRequest, index: int) -> tuple[datetime, datetime, datetime]:
    """返回第 index 份报告的生成、提交、签署时间。"""
    submit_day = req.starts_on - timedelta(days=1)
    dispatched = at(submit_day, 13, 5 + index * 2)
    submitted = at(req.ends_on + timedelta(days=5), 10, index * 10)
    signed = submitted + timedelta(hours=2, minutes=index * 10)
    return dispatched, submitted, signed


def assign_by_kind(notifications, kind: str, times: list[datetime]) -> None:
    """同一种通知按原顺序循环套用时间，保证多份报告时时间仍有先后。"""
    if not times:
        return
    items = list(notifications.filter(kind=kind).order_by("created_at", "id"))
    for index, notification in enumerate(items):
        Notification.objects.filter(pk=notification.pk).update(created_at=times[index % len(times)])


def adjust_request(req: TravelRequest) -> None:
    """重排一张单据的申请、审批、报告与通知时间。"""
    submit_day = req.starts_on - timedelta(days=1)
    submitted_at = at(submit_day, 9, 0)
    created_at = submitted_at - timedelta(hours=2)
    cost_at = submitted_at + timedelta(hours=2)
    dispatch_at = submitted_at + timedelta(hours=4)
    reporting_at = dispatch_at + timedelta(minutes=5)

    reports = list(req.reports.order_by("employee_code", "pk"))
    report_plans = []
    for index, report in enumerate(reports):
        report_plans.append((report, *report_times(req, index)))
    closed_at = max((plan[3] for plan in report_plans), default=reporting_at)

    with transaction.atomic():
        logs = list(req.logs.order_by("created_at", "pk"))
        log_times = {
            "PENDING_COST_APPROVAL": submitted_at,
            "PENDING_APPROVAL": cost_at,
            "APPROVED": dispatch_at,
            "REPORTING": reporting_at,
            "CLOSED": closed_at,
        }
        for log in logs:
            moment = log_times.get(log.to_status, closed_at)
            ProcessLog.objects.filter(pk=log.pk).update(created_at=moment)

        TravelRequest.objects.filter(pk=req.pk).update(
            created_at=created_at,
            submitted_at=submitted_at,
            closed_at=closed_at,
            updated_at=closed_at,
        )
        CheckTask.objects.filter(request=req).update(created_at=submitted_at)
        CostApproval.objects.filter(request=req).update(created_at=cost_at)
        ApprovalLog.objects.filter(request=req).update(created_at=dispatch_at)

        for report, dispatched, report_submitted, signed in report_plans:
            Report.objects.filter(pk=report.pk).update(
                created_at=dispatched,
                submitted_at=report_submitted,
                signed_at=signed,
            )
            ReportDecision.objects.filter(report=report).update(created_at=signed)
            event_times = {
                "dispatched": dispatched,
                "redispatched": dispatched,
                "submitted": report_submitted,
                "signed": signed,
            }
            for event in report.events.all():
                moment = event_times.get(event.kind)
                if moment is not None:
                    ReportEvent.objects.filter(pk=event.pk).update(created_at=moment)

        assign_by_kind(
            Notification.objects.filter(request=req),
            "reports.dispatched",
            [plan[1] for plan in report_plans],
        )
        assign_by_kind(
            Notification.objects.filter(request=req),
            "reports.submitted",
            [plan[2] for plan in report_plans],
        )
        assign_by_kind(
            Notification.objects.filter(request=req),
            "reports.signed",
            [plan[3] for plan in report_plans],
        )


def main() -> int:
    requests = TravelRequest.objects.filter(submitted_at__isnull=False).order_by(
        "starts_on", "request_no"
    )
    print(f"待调整单据：{requests.count()} 张")
    for req in requests:
        adjust_request(req)
        print(
            f"{req.request_no} {req.contact_name} "
            f"提交 {req.starts_on - timedelta(days=1)} "
            f"行程 {req.starts_on}~{req.ends_on}"
        )
    print("时间节点调整完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

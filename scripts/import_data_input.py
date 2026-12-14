"""一次性导入 data_input.xlsx：建单并模拟完整审批闭环。

三个 sheet 分别提供基本信息、行程计划、出差人员。脚本逐单：
建草稿 → 插入行程与人员 → 提交 → 费用审核通过 → 派差审批通过（无交集时）
→ 每名出差人员提交本人报告 → 部门领导逐份签署「无意见」→ 单据闭环。

真实名单与金额只从 Excel 读取，不写入代码常量。
用法（仓库根目录）：

    set -a && source .env && set +a && \
    env -u LD_LIBRARY_PATH -u LD_PRELOAD .venv/bin/python scripts/import_data_input.py
"""

import os
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402
import openpyxl  # noqa: E402

django.setup()

from django.db import transaction  # noqa: E402

from apps.core.api import Status, checkers_of  # noqa: E402
from apps.core.models import (  # noqa: E402
    City,
    Itinerary,
    Traveler,
    TravelRequest,
    TravelType,
    User,
)
from apps.core.services import approve_cost  # noqa: E402
from apps.reports.models import Report  # noqa: E402
from apps.reports.services import sign as sign_report  # noqa: E402
from apps.reports.services import submit_report  # noqa: E402
from apps.travel.services import approve as approve_dispatch  # noqa: E402
from apps.travel.services import submit as submit_request  # noqa: E402

EXCEL_PATH = Path("/home/ta/data_input.xlsx")
SHEET_BASIC = "01 基本信息"
SHEET_ITINERARY = "02 行程计划"
SHEET_TRAVELER = "03 出差人员"

# 中文出差类型 → 数据库 code，与 core 的五类固定编码一致。
TYPE_MAP = {
    "维保服务": "MAINT_SERVICE",
    "研发技术": "RND_TECH",
    "科研项目": "SCI_PROJECT",
    "经营管理": "BIZ_MGMT",
    "工艺制造": "PROCESS_MFG",
}


def _as_date(value) -> date:
    """Excel 日期单元格可能为 datetime，统一转为 date。"""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raise ValueError(f"无法识别的日期：{value!r}")


def _as_decimal(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))


def load_records():
    """读取三个 sheet，按序号归并成 {序号: 单据数据} 的有序字典。"""
    workbook = openpyxl.load_workbook(EXCEL_PATH, data_only=True)
    records = {}

    for row in workbook[SHEET_BASIC].iter_rows(min_row=2, values_only=True):
        if row[0] is None:
            continue
        seq = int(row[0])
        records[seq] = {
            "seq": seq,
            "initiator_code": str(row[4]),
            "contact_name": row[3],
            "contact_phone": row[5],
            "type_name": row[7],
            "project_name": row[8] or "",
            "project_no": row[9] or "",
            "task_source": row[10] or "",
            "objectives": row[11] or "",
            "headcount": int(row[12] or 0),
            "traffic_fee": _as_decimal(row[13]),
            "itineraries": [],
            "travelers": [],
        }

    for row in workbook[SHEET_ITINERARY].iter_rows(min_row=2, values_only=True):
        if row[0] is None:
            continue
        records[int(row[0])]["itineraries"].append(
            {
                "city": row[2],
                "starts_on": _as_date(row[3]),
                "ends_on": _as_date(row[4]),
                "task": row[5] or "",
            }
        )

    for row in workbook[SHEET_TRAVELER].iter_rows(min_row=2, values_only=True):
        if row[0] is None:
            continue
        records[int(row[0])]["travelers"].append(
            {"name": row[2], "employee_code": str(row[3]), "assignment": row[6] or ""}
        )

    return [records[seq] for seq in sorted(records)]


def pick_checker(req: TravelRequest, excluded: set[int]) -> User:
    """从费用审核员集合中取一名可审批且非本人/非出差人员的账号。"""
    candidates = sorted(checkers_of(req.travel_type), key=lambda item: item.pk)
    for candidate in candidates:
        if candidate.pk not in excluded and candidate.is_active:
            return candidate
    raise RuntimeError(f"单据 {req.contact_name} 找不到可用费用审核员")


def pick_leader(req: TravelRequest, excluded: set[int]) -> User:
    """从费用承担部门领导集合中取一名可签署且非本人/非出差人员的账号。"""
    candidates = req.cost_department.leaders.filter(is_active=True).order_by("pk")
    for candidate in candidates:
        if candidate.pk not in excluded:
            return candidate
    raise RuntimeError(f"单据 {req.contact_name} 找不到可用费用承担部门领导")


def build_report_content(record, req: TravelRequest) -> dict:
    """按 Excel 数据生成一份简单的出差报告内容。"""
    cities = "、".join(dict.fromkeys(item["city"] for item in record["itineraries"]))
    matters = record["objectives"] or record["task_source"] or req.project_name
    return {
        "location": cities[:200],
        "matters": matters[:10000],
        "source_unit": record["task_source"][:200],
        "eas_reimbursement_no": "",
        # 报告金额按单人预估交通费填入，保证为正数且两位小数。
        "eas_amount": record["traffic_fee"],
    }


def _chain_itineraries(items) -> list[dict]:
    """按开始日期串联行程：首段出发=到达，后续段出发=前段到达，城市文本转 City。"""
    legs = []
    previous_city = None
    for item in sorted(items, key=lambda it: it["starts_on"]):
        to_city = City.objects.get_or_create(name=item["city"] or "出差地")[0]
        from_city = previous_city or to_city
        legs.append(
            {
                "starts_on": item["starts_on"],
                "ends_on": item["ends_on"],
                "from_city": from_city,
                "to_city": to_city,
                "task": item["task"],
            }
        )
        previous_city = to_city
    return legs


def import_one(record) -> str:
    """导入一张单据并走完审批闭环，返回生成的单据编号。"""
    initiator = User.objects.get(username=record["initiator_code"], is_active=True)
    travel_type = TravelType.objects.get(code=TYPE_MAP[record["type_name"]], active=True)

    starts_on = min(item["starts_on"] for item in record["itineraries"])
    ends_on = max(item["ends_on"] for item in record["itineraries"])
    itinerary_legs = _chain_itineraries(record["itineraries"])
    departure_city = itinerary_legs[0]["from_city"] if itinerary_legs else None

    with transaction.atomic():
        req = TravelRequest(
            initiator=initiator,
            initiator_department=initiator.department,
            contact_name=record["contact_name"] or initiator.display_name,
            contact_phone=record["contact_phone"] or "",
            travel_type=travel_type,
            starts_on=starts_on,
            ends_on=ends_on,
            departure_city=departure_city,
            project_name=record["project_name"],
            project_no=record["project_no"],
            task_source=record["task_source"],
            objectives=record["objectives"],
            traffic_fee=record["traffic_fee"],
            status=Status.DRAFT,
        )
        req.save()

        for leg in itinerary_legs:
            Itinerary.objects.create(request=req, **leg)

        traveler_ids = set()
        for item in record["travelers"]:
            user = User.objects.get(username=item["employee_code"], is_active=True)
            traveler_ids.add(user.pk)
            Traveler.objects.create(
                request=req,
                user=user,
                employee_code=user.username,
                name=user.display_name or user.username,
                assignment=item["assignment"],
            )

        excluded = {initiator.pk} | traveler_ids
        checker = pick_checker(req, excluded)
        leader = pick_leader(req, excluded)

        submit_request(req, initiator)
        req.refresh_from_db()

        approve_cost(req, checker, "无意见")
        req.refresh_from_db()
        if req.status == Status.PENDING_APPROVAL:
            approve_dispatch(req, leader, comment="无意见")
            req.refresh_from_db()
        if req.status != Status.REPORTING:
            raise RuntimeError(f"单据 {req.request_no} 未进入报告阶段：{req.status}")

        reports = list(Report.objects.filter(request=req).select_related("traveler__user"))
        if len(reports) != len(traveler_ids):
            raise RuntimeError(f"单据 {req.request_no} 报告数与出差人数不一致")

        content = build_report_content(record, req)
        for report in reports:
            submit_report(report, report.traveler.user, dict(content), submit=True)

        # 全部报告提交后再逐份签署，最后一份触发 AND-join 闭环。
        for report in reports:
            report.refresh_from_db()
            sign_report(report, leader, "无意见")

        req.refresh_from_db()
        if req.status != Status.CLOSED:
            raise RuntimeError(f"单据 {req.request_no} 未闭环：{req.status}")
        return req.request_no


def main() -> int:
    records = load_records()
    print(f"待导入单据：{len(records)} 张")
    for record in records:
        request_no = import_one(record)
        print(f"序号 {record['seq']:>2} 已闭环：{request_no}")
    print(f"导入完成，闭环 {len(records)} 张。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

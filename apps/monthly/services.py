"""财务分析统计：部门出差情况与出差类型情况。

口径（已与业务确认）：
- 时间：按单据申请提交月份（submitted_at，Asia/Shanghai）筛选；
- 状态：全部已提交且未取消（不含草稿与已取消）；
- 金额：按现行费用标准实时计算的预估费用（级别 × 城市类别 × 分段天数 + 交通费 × 人数）；
- 部门视角：出差人员所属部门看出差人次；
- 出差占比：取已填写出差报告人员的所在部门，按报告 EAS 差旅金额计算占比，
  一级为预算统计部门（二级部门），内部小块为其下级部门（三级组）；
- TOP10 项目：按项目号归集报告 EAS 差旅金额，降序取前 10，其余合并为「其他」。
"""

import re
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.utils import timezone

from apps.budget.api import estimate_map
from apps.core.api import (
    Department,
    RoleCode,
    Status,
    Traveler,
    TravelRequest,
    budget_department_map,
    budget_departments,
    has_role,
)
from apps.reports.api import eas_report_rows

TZ = ZoneInfo("Asia/Shanghai")
MONTH_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

# 统计范围：全部已提交且未取消（不含草稿与已取消）。
COUNTED_STATUSES = tuple(
    code for code, _label in Status.choices if code not in (Status.DRAFT, Status.CANCELLED)
)

# 导出分块：参数名 -> (工作表名, 列标题, 数据键)；数据键顺序与列标题一一对应。
EXPORT_BLOCKS = {
    "traveler_dept": ("各部门出差人次", ["部门", "出差人次", "人次占比"], ("count", "share")),
    "dept_share": (
        "各部门出差占比",
        ["二级部门 / 三级部门", "EAS 差旅金额（元）", "金额占比"],
        ("amount", "share"),
    ),
    "project_top": (
        "TOP10项目",
        ["项目（项目号 / 名称前6字）", "EAS 差旅金额（元）", "金额占比"],
        ("amount", "share"),
    ),
    "travel_type": (
        "各出差类型支出",
        ["出差类型", "单数", "预估金额（元）", "金额占比"],
        ("count", "amount", "share"),
    ),
}


def can_view_finance(user) -> bool:
    """财务分析入口：业务管理员、成本人员、系统管理员与超级管理员。"""
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    if user.is_superuser:
        return True
    return any(
        has_role(user, code)
        for code in (RoleCode.BUSINESS_ADMIN, RoleCode.COST_STAFF, RoleCode.SYSTEM_ADMIN)
    )


def parse_month(value) -> date | None:
    """把 ``YYYY-MM`` 解析为当月首日；非法输入返回 None。"""
    if not value or not MONTH_PATTERN.match(value):
        return None
    year, month = value.split("-")
    return date(int(year), int(month), 1)


def month_window(month: date) -> tuple[datetime, datetime]:
    """月份的提交时间窗口 [当月首日, 次月首日)，上海时区。"""
    start = datetime(month.year, month.month, 1, tzinfo=TZ)
    if month.month == 12:
        end = datetime(month.year + 1, 1, 1, tzinfo=TZ)
    else:
        end = datetime(month.year, month.month + 1, 1, tzinfo=TZ)
    return start, end


def month_label(month: date) -> str:
    return f"{month.year}年{month.month}月"


def _shift_month(month: date, delta: int) -> date:
    """按自然月平移，返回目标月首日。"""
    index = month.year * 12 + (month.month - 1) + delta
    return date(index // 12, index % 12 + 1, 1)


def _scope_department_ids(department) -> set[int] | None:
    """部门及其子部门的部门主键集合，用于把子部门归并到统计部门。

    未传部门时返回 None，表示不额外过滤。
    """
    if department is None:
        return None
    mapping = budget_department_map()
    return {pk for pk, target in mapping.items() if target.pk == department.pk}


def trend_months(
    count: int = 6,
    end_month: date | None = None,
    department=None,
    estimate_cache: dict | None = None,
) -> dict:
    """近 N 个月预估费用趋势（单位万元），按申请提交月份统计。

    无 EAS 导入数据，金额为按现行费用标准实时计算的预估费用。
    传入部门时只统计费用承担部门为该部门的单据。
    ``estimate_cache`` 与财务分析共享，避免同一批单据重复计算预估。
    """
    today = timezone.localdate()
    end = end_month or date(today.year, today.month, 1)
    months = [_shift_month(end, -offset) for offset in range(count - 1, -1, -1)]
    # 一次取出区间内全部单据再做月度分桶，避免每个月重复查询标准、城市、人员与行程。
    start_at, _ = month_window(months[0])
    _, end_at = month_window(months[-1])
    queryset = TravelRequest.objects.filter(
        submitted_at__gte=start_at,
        submitted_at__lt=end_at,
        status__in=COUNTED_STATUSES,
    )
    if department is not None:
        queryset = queryset.filter(cost_department_id__in=_scope_department_ids(department))
    requests = list(queryset)
    estimates = estimate_map(requests, cache=estimate_cache)
    buckets = {month: Decimal("0.00") for month in months}
    for req in requests:
        month_key = timezone.localtime(req.submitted_at).date().replace(day=1)
        if month_key in buckets:
            buckets[month_key] += estimates[req.pk]
    labels, values, raw = [], [], []
    for month in months:
        total = buckets[month]
        labels.append(f"{month.month}月")
        values.append(float((total / Decimal("10000")).quantize(Decimal("0.01"))))
        raw.append(total)
    return {
        "months": [month_label(month) for month in months],
        "labels": labels,
        "values": values,
        "unit": "万元",
        "has_data": any(raw),
        "total_label": f"{sum(raw, Decimal('0.00')):,.2f}",
    }


def available_months(department=None) -> list[date]:
    """已有已提交未取消单据的月份，倒序排列；可按费用承担部门过滤。"""
    queryset = TravelRequest.objects.filter(submitted_at__isnull=False).filter(
        status__in=COUNTED_STATUSES
    )
    if department is not None:
        queryset = queryset.filter(cost_department_id__in=_scope_department_ids(department))
    return list(queryset.dates("submitted_at", "month", order="DESC"))


def _counted_requests(month: date, department=None) -> list[TravelRequest]:
    start, end = month_window(month)
    queryset = (
        TravelRequest.objects.filter(submitted_at__gte=start, submitted_at__lt=end)
        .filter(status__in=COUNTED_STATUSES)
        .select_related("initiator_department", "cost_department", "travel_type")
    )
    if department is not None:
        queryset = queryset.filter(cost_department_id__in=_scope_department_ids(department))
    return list(queryset)


def _share(part, total) -> str:
    if not total:
        return "—"
    return f"{Decimal(part) / Decimal(total) * 100:.1f}%"


def _third_level_name(department_id, scope_id: int, nodes: dict) -> str:
    """把出差人员所在部门归到统计部门的直接下级（三级组）。

    人员直接挂在二级部门时记为「部门直属」；更深的层级沿 parent 上溯到
    该统计部门的第一层子部门，保证矩形树图一级色块与内部小块两级。
    """
    current = nodes.get(department_id)
    if current is None:
        return "未维护部门"
    if current.pk == scope_id:
        return "部门直属"
    seen: set[int] = set()
    while current is not None and current.pk not in seen:
        seen.add(current.pk)
        if current.parent_id == scope_id:
            return current.name
        current = nodes.get(current.parent_id)
    return nodes[department_id].name


def _dept_share_rows(rows: list[dict], mapping: dict) -> tuple[list[dict], list[dict]]:
    """按报告 EAS 差旅金额生成部门出差占比表格与矩形树图数据。

    一级色块为预算统计部门（二级部门），内部小块为其下级部门（三级组）；
    占比分母只包含能归并到四个统计部门的报告金额。
    """
    nodes = {item.pk: item for item in Department.objects.only("id", "name", "parent_id")}
    buckets: dict[int, dict] = {}
    for row in rows:
        target = mapping.get(row["department_id"])
        if target is None:
            continue
        amount = row["eas_amount"]
        group = _third_level_name(row["department_id"], target.pk, nodes)
        bucket = buckets.setdefault(target.pk, {"total": Decimal("0.00"), "groups": {}})
        bucket["total"] += amount
        bucket["groups"][group] = bucket["groups"].get(group, Decimal("0.00")) + amount

    total = sum((bucket["total"] for bucket in buckets.values()), Decimal("0.00"))
    table: list[dict] = []
    chart_nodes: list[dict] = []
    ordered = sorted(buckets.items(), key=lambda item: (-item[1]["total"], nodes[item[0]].name))
    for scope_pk, bucket in ordered:
        scope = nodes[scope_pk]
        groups = sorted(bucket["groups"].items(), key=lambda item: (-item[1], item[0]))
        for group, amount in groups:
            table.append(
                {
                    "label": f"{scope.name} / {group}",
                    "dept": scope.name,
                    "group": group,
                    "amount": amount,
                    "amount_label": f"{amount:,.2f}",
                    "share": _share(amount, total),
                }
            )
        chart_nodes.append(
            {
                "name": scope.name,
                "value": float(bucket["total"]),
                "share": _share(bucket["total"], total),
                "children": [
                    {
                        "name": group,
                        "value": float(amount),
                        "share": _share(amount, total),
                    }
                    for group, amount in groups
                ],
            }
        )
    return table, chart_nodes


def _project_top_rows(rows: list[dict], limit: int = 10) -> list[dict]:
    """按项目号归集报告 EAS 差旅金额，降序取前 N，其余合并为「其他」。"""
    buckets: dict[str, dict] = {}
    for row in rows:
        project_no = row["project_no"].strip()
        project_name = row["project_name"].strip()
        key = project_no or project_name or "未填写项目"
        bucket = buckets.setdefault(
            key, {"project_no": project_no, "project_name": project_name, "amount": Decimal("0.00")}
        )
        bucket["amount"] += row["eas_amount"]
        if not bucket["project_name"]:
            bucket["project_name"] = project_name

    ordered = sorted(
        buckets.items(),
        key=lambda item: (-item[1]["amount"], item[0]),
    )
    total = sum((row["amount"] for _, row in ordered), Decimal("0.00"))
    selected = ordered[:limit]
    rest = ordered[limit:]
    table = [
        {
            "label": f"{row['project_no']} {row['project_name'][:6]}".strip() or "未填写项目",
            "amount": row["amount"],
            "amount_label": f"{row['amount']:,.2f}",
            "share": _share(row["amount"], total),
        }
        for _, row in selected
    ]
    if rest:
        amount = sum((row["amount"] for _, row in rest), Decimal("0.00"))
        table.append(
            {
                "label": f"其他（{len(rest)} 个项目）",
                "amount": amount,
                "amount_label": f"{amount:,.2f}",
                "share": _share(amount, total),
            }
        )
    return table


def finance_workbook(month: date | None = None, block: str | None = None):
    """生成导出工作簿：概览 + 每个统计维度一张同数据工作表。

    block 传入 EXPORT_BLOCKS 的键时只导出该维度。
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    stats = finance_stats(month)
    workbook = Workbook()
    workbook.remove(workbook.active)
    bold = Font(bold=True)
    centered = Alignment(horizontal="center")

    overview = workbook.create_sheet("概览")
    overview.column_dimensions["B"].width = 28
    overview.column_dimensions["C"].width = 24
    overview["B2"] = "维保差旅 · 财务分析"
    overview["B2"].font = bold
    rows = [
        ("统计月份（按申请提交月份）", stats["month_label"]),
        ("出差单数", stats["kpis"]["requests"]),
        ("出差人次", stats["kpis"]["travelers"]),
        ("预估费用总额（元）", stats["kpis"]["estimate"]),
        ("涉及部门数", stats["kpis"]["departments"]),
        ("状态范围", "全部已提交且未取消（不含草稿与已取消）"),
        ("金额口径", "按现行费用标准实时计算的预估费用"),
    ]
    for index, (label, value) in enumerate(rows, start=3):
        overview.cell(row=index, column=2, value=label).font = bold
        overview.cell(row=index, column=3, value=value)

    blocks = [block] if block in EXPORT_BLOCKS else list(EXPORT_BLOCKS)
    for name in blocks:
        title, headers, keys = EXPORT_BLOCKS[name]
        sheet = workbook.create_sheet(title)
        width = {"travel_type": 24, "project_top": 34}.get(name, 30)
        sheet.column_dimensions["B"].width = width
        for offset, _header in enumerate(headers[1:], start=3):
            sheet.column_dimensions[chr(64 + offset)].width = 16
        sheet["B2"] = f"{title}（{stats['month_label']}）"
        sheet["B2"].font = bold
        for offset, header in enumerate(headers, start=2):
            cell = sheet.cell(row=4, column=offset, value=header)
            cell.font = bold
            cell.alignment = centered
        data = stats[name]
        for index, row in enumerate(data, start=5):
            sheet.cell(row=index, column=2, value=row["label"])
            for offset, key in enumerate(keys, start=3):
                if key in row:
                    sheet.cell(row=index, column=offset, value=row[key])
        if data:
            total_row = sheet.cell(row=5 + len(data), column=2, value="合计")
            total_row.font = bold
        # 占比列为文本，不参与合计；数值列按列求和。
        for offset, key in enumerate(keys, start=3):
            values = [row[key] for row in data if key in row]
            if values and isinstance(values[0], int | Decimal):
                sheet.cell(row=5 + len(data), column=offset, value=sum(values)).font = bold
    return workbook, stats["month"]


def finance_stats(
    month: date | None = None, department=None, estimate_cache: dict | None = None
) -> dict:
    """统计一个提交月份的部门出差情况与出差类型情况。

    month 为空时取最近有数据的月份（没有数据则取当前月）。
    传入部门时只统计费用承担部门为该部门的单据。
    ``estimate_cache`` 与趋势统计共享，避免同一批单据重复计算预估。
    """
    month = month or (available_months(department)[:1] or [None])[0]
    if month is None:
        today = timezone.localdate()
        month = date(today.year, today.month, 1)
    mapping = budget_department_map()
    # 只统计归并到四个预算统计部门内的单据；见习、外派项目组等不计入。
    requests = [
        req for req in _counted_requests(month, department) if req.cost_department_id in mapping
    ]
    estimates = estimate_map(requests, cache=estimate_cache)
    total_estimate = sum(estimates.values(), Decimal("0.00"))

    traveler_counts: dict[str, int] = {}
    if requests:
        rows = Traveler.objects.filter(
            request_id__in=[req.pk for req in requests], removed_at__isnull=True
        ).select_related("user")
        for traveler in rows:
            target = mapping.get(traveler.user.department_id)
            if target is None:
                continue
            traveler_counts[target.name] = traveler_counts.get(target.name, 0) + 1
    traveler_total = sum(traveler_counts.values())

    type_rows: dict[str, dict] = {}
    for req in requests:
        row = type_rows.setdefault(
            req.travel_type.name,
            {"label": req.travel_type.name, "count": 0, "amount": Decimal("0.00")},
        )
        row["count"] += 1
        row["amount"] += estimates[req.pk]

    traveler_dept = [
        {"label": label, "count": count, "share": _share(count, traveler_total)}
        for label, count in sorted(traveler_counts.items())
    ]
    traveler_dept.sort(key=lambda row: (-row["count"], row["label"]))

    # 出差占比与 TOP10 项目都以出差报告填写的 EAS 差旅金额为口径。
    report_rows = eas_report_rows([req.pk for req in requests])
    dept_share, dept_share_nodes = _dept_share_rows(report_rows, mapping)
    project_top = _project_top_rows(report_rows)

    travel_type = sorted(
        type_rows.values(), key=lambda row: (-row["amount"], -row["count"], row["label"])
    )
    for row in travel_type:
        row["share"] = _share(row["amount"], total_estimate)
        row["amount_label"] = f"{row['amount']:,.2f}"

    return {
        "month": month,
        "month_label": month_label(month),
        "months": available_months(department),
        "has_data": bool(requests),
        "kpis": {
            "requests": len(requests),
            "travelers": traveler_total,
            "estimate": total_estimate,
            "estimate_label": f"{total_estimate:,.2f}",
            "departments": len(traveler_counts),
        },
        "traveler_dept": traveler_dept,
        "dept_share": dept_share,
        "project_top": project_top,
        "travel_type": travel_type,
        "chart": {
            "traveler_dept": {
                "categories": [row["label"] for row in traveler_dept],
                "values": [row["count"] for row in traveler_dept],
                "unit": "人次",
            },
            "dept_share": {
                "nodes": dept_share_nodes,
                "unit": "元",
            },
            "project_top": {
                "categories": [row["label"] for row in project_top],
                "values": [float(row["amount"]) for row in project_top],
                "unit": "元",
            },
            "travel_type": {
                "categories": [row["label"] for row in travel_type],
                "values": [float(row["amount"]) for row in travel_type],
                "unit": "元",
            },
        },
    }


def report_completion_stats() -> dict:
    """各部门出差报告完成情况（截止当前时间，全量累计）。

    分母口径：报告行由出差审批书完成二级审批（费用审核 + 派差审批）后按出差人员
    清单派发，因此报告行数即应完成数；作废报告与已移除人员不计入。
    按出差人员所属部门归并到四个预算统计部门，返回各部门饼图数据与总体完成率。
    """
    from apps.reports.api import department_report_progress

    mapping = budget_department_map()
    buckets: dict[int, dict] = {}
    for row in department_report_progress():
        target = mapping.get(row["department_id"])
        if target is None:
            continue
        bucket = buckets.setdefault(target.pk, {"total": 0, "signed": 0})
        bucket["total"] += row["total"]
        bucket["signed"] += row["signed"]

    departments = []
    for department in budget_departments().order_by("name"):
        bucket = buckets.get(department.pk) or {"total": 0, "signed": 0}
        total = bucket["total"]
        signed = bucket["signed"]
        departments.append(
            {
                "label": department.name,
                "total": total,
                "signed": signed,
                "pending": total - signed,
                "rate": round(signed / total * 100) if total else 0,
            }
        )
    total = sum(row["total"] for row in departments)
    signed = sum(row["signed"] for row in departments)
    return {
        "departments": departments,
        "total": total,
        "signed": signed,
        "pending": total - signed,
        "rate": round(signed / total * 100) if total else 0,
        "has_data": total > 0,
    }


def rejection_stats() -> dict:
    """驳回申请数与节约金额（截止当前时间，全量累计）。

    申请单被费用审核或派差审批驳回后进入 REVISION 且流程终止，不会实际出差；
    按现行费用标准实时计算的预估费用即未发生的差旅支出，作为节约金额。
    """
    requests = list(TravelRequest.objects.filter(status=Status.REVISION))
    estimates = estimate_map(requests)
    total = sum(estimates.values(), Decimal("0.00"))
    return {"count": len(requests), "amount": total, "amount_label": f"{total:,.2f}"}

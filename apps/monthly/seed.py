"""演示数据：monthly 财务分析的多月份单据（跨部门出差、五种类型、多状态）。

口径与统计页一致：submitted_at 预置到对应月份，状态为全部已提交且未取消。
不动 core seed 的主流程演示设定（演示发起部门保持无领导，主流程仍走人工派差审批）；
财务分析演示单据由「演示项目部门」发起，其领导在费用承担部门领导集合内，
交集非空可走到已通过状态；演示发起部门的单据停留在待审批状态。
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from apps.core.api import (
    City,
    Department,
    Itinerary,
    Status,
    Traveler,
    TravelRequest,
    TravelType,
    User,
    WorkflowMode,
    approve_cost,
    current_workflow_mode,
    transition,
)
from apps.reports.api import dispatch

TZ = ZoneInfo("Asia/Shanghai")
MARKER = "演示财务分析"

# (编号, 发起人, 出差类型, 出差人员, 城市, 天数, 交通费)。
# 发起人/出差人员的键见 _ensure_users；DEPT2-* 为演示项目部门，其余为演示发起部门。
PLAN = [
    (
        "A",
        "INITIATOR",
        "MAINT_SERVICE",
        ("INITIATOR", "TRAVELER-1", "TRAVELER-2"),
        "广州",
        4,
        "900.00",
    ),
    ("B", "DEPT2-INITIATOR", "RND_TECH", ("DEPT2-TRAVELER-1", "TRAVELER-1"), "深圳", 3, "600.00"),
    ("C", "INITIATOR", "SCI_PROJECT", ("TRAVELER-2",), "佛山", 2, "300.00"),
    ("D", "DEPT2-INITIATOR", "BIZ_MGMT", ("DEPT2-TRAVELER-2",), "北京", 5, "1500.00"),
    (
        "E",
        "DEPT2-INITIATOR",
        "PROCESS_MFG",
        ("DEPT2-TRAVELER-1", "DEPT2-TRAVELER-2", "TRAVELER-2"),
        "杭州",
        6,
        "2000.00",
    ),
]

USERS = {
    # (后缀, 部门键, 级别, 可作为出差人员)
    "DEPT2-LEADER": ("DEPT2", "B", False),
    "DEPT2-INITIATOR": ("DEPT2", "A", True),
    "DEPT2-TRAVELER-1": ("DEPT2", "B", True),
    "DEPT2-TRAVELER-2": ("DEPT2", "C", True),
}


def _shift_month(month: date, offset: int) -> date:
    total = month.year * 12 + month.month - 1 + offset
    return date(total // 12, total % 12 + 1, 1)


@transaction.atomic
def _ensure_users(users: dict) -> dict:
    """创建演示项目部门及其账号，其领导加入费用承担部门领导集合（交集非空）。"""
    second, _ = Department.objects.get_or_create(
        code="DEMO-DEPT-2", defaults={"name": "演示项目部门"}
    )
    created = {}
    for suffix, (department, level, eligible) in USERS.items():
        user, _ = User.objects.get_or_create(
            username=f"DEMO-{suffix}",
            defaults={
                "display_name": f"演示 {suffix}",
                "department": second if department == "DEPT2" else users[department],
                "eligible_traveler": eligible,
                "travel_level": level,
            },
        )
        created[suffix] = user
    second.leaders.add(created["DEPT2-LEADER"])
    cost_department = users["LEADER"].department
    cost_department.leaders.add(created["DEPT2-LEADER"])
    return created


def _overlap(req, initiator) -> bool:
    """派差硬校验同款判断：费用承担部门与牵头人部门领导集合是否有交集。"""
    cost_ids = set(req.cost_department.leaders.values_list("pk", flat=True))
    initiator_ids = set(initiator.department.leaders.values_list("pk", flat=True))
    return bool(cost_ids & initiator_ids)


def _approve(req, initiator, checker, mode) -> None:
    if mode == WorkflowMode.APPROVAL:
        transition(req, Status.PENDING_COST_APPROVAL, initiator)
        approve_cost(req, checker, "演示：费用审批通过")
    elif _overlap(req, initiator):
        transition(req, Status.APPROVED, initiator, "演示：领导集合交集非空，自动跳过")
        dispatch(req)
    else:
        transition(req, Status.PENDING_APPROVAL, initiator, "演示：发起部门无领导，走人工派差")


def _keep_pending(req, initiator) -> None:
    transition(req, Status.PENDING_COST_APPROVAL, initiator)


@transaction.atomic
def seed_demo(users: dict) -> None:
    if TravelRequest.objects.filter(objectives__startswith=MARKER).exists():
        return
    if not TravelType.objects.filter(code="MAINT_SERVICE").exists():
        return
    people = {**users, **_ensure_users(users)}
    mode = current_workflow_mode()
    today = timezone.localdate()
    base = date(today.year, today.month, 1)
    for offset in (2, 1, 0):
        month = _shift_month(base, -offset)
        label = f"{month.year}年{month.month}月"
        for key, initiator_key, type_code, traveler_keys, city, days, traffic in PLAN:
            if offset == 0 and key == "E":
                continue  # 当月少一单，保持各月数据有差异。
            initiator = people[initiator_key]
            kind = TravelType.objects.get(code=type_code)
            starts_on = date(month.year, month.month, 15)
            # submitted_at 只能在首次创建时预置，更新会被模型守卫拦截。
            req = TravelRequest.objects.create(
                initiator=initiator,
                initiator_department=initiator.department,
                contact_name="演示财务分析联系人",
                travel_type=kind,
                starts_on=starts_on,
                ends_on=starts_on + timedelta(days=days - 1),
                objectives=f"{MARKER} · {label} · {kind.name} · {key}",
                traffic_fee=Decimal(traffic),
                submitted_at=datetime(month.year, month.month, 10, 9, tzinfo=TZ),
            )
            demo_city = City.objects.get_or_create(name=city)[0]
            Itinerary.objects.create(
                request=req,
                starts_on=starts_on,
                ends_on=req.ends_on,
                from_city=demo_city,
                to_city=demo_city,
            )
            for traveler_key in traveler_keys:
                person = people[traveler_key]
                Traveler.objects.create(
                    request=req,
                    user=person,
                    employee_code=person.username,
                    name=person.display_name,
                )
            if offset == 0 and key == "D" and mode == WorkflowMode.APPROVAL:
                # 当月保留一单待费用审批，其余演示单据推进到已通过。
                _keep_pending(req, initiator)
            else:
                _approve(req, initiator, users["CHECKER"], mode)

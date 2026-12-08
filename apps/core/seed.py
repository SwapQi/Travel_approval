from django.db import transaction

from .enums import RoleCode, TravelLevel, WorkflowMode
from .models import Department, Role, TravelType, User, WorkflowConfiguration
from .services import switch_workflow

# 演示账号的差旅级别：覆盖 A/B/C 三档，便于核对分段费用标准。
_LEVELS = {
    "ADMIN": TravelLevel.A,
    "INITIATOR": TravelLevel.A,
    "TRAVELER-1": TravelLevel.B,
    "TRAVELER-2": TravelLevel.C,
    "LEADER": TravelLevel.B,
    "CHECKER": TravelLevel.C,
    "COST-STAFF": TravelLevel.C,
}


@transaction.atomic
def seed_demo() -> dict:
    """创建纯虚构演示账号，默认不可密码登录。"""
    dept, _ = Department.objects.get_or_create(code="DEMO-DEPT", defaults={"name": "演示发起部门"})
    # 费用承担部门与发起部门分开，领导集合无交集，派差审批需人工执行，便于闭环验证。
    cost_dept, _ = Department.objects.get_or_create(
        code="DEMO-COST-DEPT", defaults={"name": "演示费用承担部门"}
    )
    users = {}
    for suffix in (
        "ADMIN",
        "INITIATOR",
        "TRAVELER-1",
        "TRAVELER-2",
        "LEADER",
        "CHECKER",
        "COST-STAFF",
    ):
        code = f"DEMO-{suffix}"
        # 牵头人也作为出差人员参与（由牵头人 + 2 名人员组成 3 人小组）。
        eligible = suffix.startswith("TRAVELER") or suffix == "INITIATOR"
        level = _LEVELS[suffix]
        user, created = User.objects.get_or_create(
            username=code,
            defaults={
                "display_name": f"演示 {suffix}",
                "department": cost_dept if suffix in ("LEADER", "COST-STAFF") else dept,
                "eligible_traveler": eligible,
                "travel_level": level,
                "is_staff": suffix == "ADMIN",
                "is_superuser": suffix == "ADMIN",
            },
        )
        if created:
            user.set_unusable_password()
            user.save(update_fields=["password"])
        else:
            changed = []
            if user.eligible_traveler != eligible:
                user.eligible_traveler = eligible
                changed.append("eligible_traveler")
            if user.travel_level != level:
                user.travel_level = level
                changed.append("travel_level")
            if changed:
                user.save(update_fields=changed)
        users[suffix] = user
    for code, label in RoleCode.choices:
        Role.objects.get_or_create(code=code, defaults={"name": label})
    users["CHECKER"].roles.add(Role.objects.get(code=RoleCode.CHECKER))
    users["LEADER"].roles.add(Role.objects.get(code=RoleCode.COST_LEADER))
    # 成本人员与系统管理员可维护费用池、城市标准与主要城市名单。
    users["COST-STAFF"].roles.add(Role.objects.get(code=RoleCode.COST_STAFF))
    users["ADMIN"].roles.add(Role.objects.get(code=RoleCode.SYSTEM_ADMIN))
    # 领导只属于费用承担部门，避免发起部门领导集合与费用部门交集非空而自动跳过派差审批。
    if users["LEADER"].department_id != cost_dept.pk:
        users["LEADER"].department = cost_dept
        users["LEADER"].save(update_fields=["department"])
    dept.leaders.remove(users["LEADER"])
    cost_dept.leaders.add(users["LEADER"])
    for code, label in [
        ("MAINT_SERVICE", "维保服务"),
        ("RND_TECH", "研发技术"),
        ("SCI_PROJECT", "科研项目"),
        ("BIZ_MGMT", "经营管理"),
        ("PROCESS_MFG", "工艺制造"),
    ]:
        kind, _ = TravelType.objects.get_or_create(
            code=code,
            defaults={
                "name": label,
                "cost_department": cost_dept,
            },
        )
        if kind.cost_department_id != cost_dept.pk:
            kind.cost_department = cost_dept
            kind.save(update_fields=["cost_department"])
        kind.checkers.add(users["CHECKER"])
    if not WorkflowConfiguration.objects.exists():
        switch_workflow(WorkflowMode.APPROVAL, users["ADMIN"])
    return users

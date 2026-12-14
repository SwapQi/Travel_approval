from datetime import date
from types import SimpleNamespace

import pytest

from apps.core.api import (
    Department,
    Role,
    RoleCode,
    Status,
    Traveler,
    TravelRequest,
    TravelType,
    User,
    WorkflowMode,
    switch_workflow,
    transition,
)
from apps.reports.api import dispatch


@pytest.fixture(autouse=True)
def _disable_live_traffic(settings):
    """测试默认关闭 12306 取价，避免联网与超时；需要时在用例内覆盖。"""
    settings.TRAFFIC_FEE_ENABLED = False


@pytest.fixture
def factory(db):
    def create(mode=WorkflowMode.CHECK_ONLY, overlap=True, count=2, approved=True):
        # 测试组织纳入预算统计范围，覆盖 pool_overview / finance_stats 的四部门口径。
        dept = Department.objects.create(code="TEST-D", name="测试发起部门", budget_scope=True)
        cost = Department.objects.create(code="TEST-C", name="测试费用部门", budget_scope=True)

        def user(code, department=dept, **kwargs):
            return User.objects.create(
                username=code, display_name=code, department=department, **kwargs
            )

        admin = user("TEST-ADMIN", is_superuser=True, is_staff=True)
        initiator = user("TEST-INITIATOR")
        checker = user("TEST-CHECKER")
        checker2 = user("TEST-CHECKER-2")
        leader = user("TEST-LEADER", cost)
        leader2 = user("TEST-LEADER-2", cost)
        outsider = user("TEST-OUTSIDER")
        travelers = [
            user(f"TEST-TRAVELER-{index}", eligible_traveler=True) for index in range(count)
        ]
        for code, label in RoleCode.choices:
            Role.objects.get_or_create(code=code, defaults={"name": label})
        cost.leaders.add(leader, leader2)
        if overlap:
            dept.leaders.add(leader)
        kind = TravelType.objects.create(
            code="MAINT_SERVICE", name="测试维保服务类", cost_department=cost
        )
        kind.checkers.add(checker, checker2)
        switch_workflow(mode, admin)
        req = TravelRequest.objects.create(
            initiator=initiator,
            initiator_department=dept,
            contact_name="测试联系人",
            travel_type=kind,
            starts_on=date(2026, 11, 1),
            ends_on=date(2026, 11, 2),
        )
        for person in travelers:
            Traveler.objects.create(
                request=req, user=person, employee_code=person.username, name=person.display_name
            )
        if approved:
            target = (
                Status.PENDING_COST_APPROVAL
                if mode == WorkflowMode.APPROVAL
                else Status.APPROVED
                if overlap
                else Status.PENDING_APPROVAL
            )
            transition(req, target, initiator)
            if target == Status.APPROVED:
                dispatch(req)
        return SimpleNamespace(
            req=req,
            admin=admin,
            initiator=initiator,
            checker=checker,
            checker2=checker2,
            leader=leader,
            leader2=leader2,
            outsider=outsider,
            travelers=travelers,
            dept=dept,
            cost=cost,
            kind=kind,
        )

    return create

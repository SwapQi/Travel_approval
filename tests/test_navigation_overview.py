import pytest
from django.urls import reverse

from apps.core.api import (
    Role,
    RoleCode,
    Status,
    Traveler,
    TravelRequest,
    TravelType,
    WorkflowMode,
)
from apps.travel.selectors import check_tasks_for
from apps.travel.services import submit

BASE_ITEMS = [
    ("core:home", "工作台"),
    ("travel:mine", "我的出差审批表"),
    ("reports:mine", "我的出差报告"),
    ("core:profile", "我的账号"),
]


def grant(user, code):
    user.roles.add(Role.objects.get(code=code))


def make_draft(data, kind=None):
    req = TravelRequest.objects.create(
        initiator=data.initiator,
        initiator_department=data.dept,
        contact_name="测试联系人",
        travel_type=kind or data.kind,
        starts_on=data.req.starts_on,
        ends_on=data.req.ends_on,
        project_name="待审核任务",
    )
    for person in data.travelers:
        Traveler.objects.create(
            request=req, user=person, employee_code=person.username, name=person.display_name
        )
    return req


@pytest.mark.parametrize("role", ["initiator", "outsider", "checker", "leader", "admin"])
def test_basic_navigation_visible_for_all_roles(client, factory, role):
    """基础四项菜单对所有角色固定显示，且工作台不再展示最近的出差任务。"""
    data = factory()
    client.force_login(getattr(data, role))
    response = client.get(reverse("core:home"))
    html = response.content.decode()
    assert response.status_code == 200
    for url_name, label in BASE_ITEMS:
        assert f'href="{reverse(url_name)}"' in html
        assert label in html
    assert "最近的出差任务" not in html


def test_profile_page_shows_identity_and_password_entry(client, factory):
    data = factory()
    grant(data.leader, RoleCode.COST_LEADER)
    client.force_login(data.leader)
    response = client.get(reverse("core:profile"))
    html = response.content.decode()
    assert response.status_code == 200
    assert data.leader.username in html
    assert data.cost.name in html
    assert "费用承担部门领导" in html
    assert f'href="{reverse("core:password-change")}"' in html


def test_management_group_hidden_for_plain_user(client, factory):
    data = factory()
    client.force_login(data.initiator)
    html = client.get(reverse("core:home")).content.decode()
    assert "管理与分析" not in html
    assert reverse("core:overview") not in html


def test_cost_staff_sees_finance_and_overview_controls(client, factory):
    data = factory()
    grant(data.outsider, RoleCode.COST_STAFF)
    client.force_login(data.outsider)
    html = client.get(reverse("core:home")).content.decode()
    assert "管理与分析" in html
    assert "财务分析" in html
    assert f'href="{reverse("core:overview")}"' in html
    start = html.index('t-core-nav-group">管理与分析')
    assert html.index("财务分析", start) > start
    assert html.index("事业部总览", start) > start


def test_system_admin_sees_admin_controls_without_overview(client, factory):
    data = factory()
    grant(data.travelers[0], RoleCode.SYSTEM_ADMIN)
    client.force_login(data.travelers[0])
    html = client.get(reverse("core:home")).content.decode()
    assert "管理与分析" in html
    assert "账号与角色" in html
    assert "操作日志" in html
    assert reverse("core:overview") not in html


def test_checker_sees_only_approval_controls(client, factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    req = make_draft(data)
    submit(req, data.initiator)
    grant(data.checker, RoleCode.CHECKER)
    client.force_login(data.checker)
    html = client.get(reverse("core:home")).content.decode()
    assert "管理与分析" in html
    assert "审批台（费用审核）" in html
    start = html.index('t-core-nav-group">管理与分析')
    assert html.index("审批台（费用审核）", start) > start
    assert reverse("core:overview") not in html
    assert check_tasks_for(data.checker).filter(request=req).exists()


def test_cost_leader_home_module_without_overview_entry(client, factory):
    data = factory(mode=WorkflowMode.CHECK_ONLY, overlap=False, approved=False)
    req = make_draft(data)
    submit(req, data.initiator)
    grant(data.leader, RoleCode.COST_LEADER)
    client.force_login(data.leader)
    html = client.get(reverse("core:home")).content.decode()
    # 部门领导只看到本部门费用预览，不出现事业部总览与独立总览入口。
    assert "本部门费用概览" in html
    assert reverse("core:overview") not in html
    assert "审批台（派差审批）" in html
    start = html.index('t-core-nav-group">管理与分析')
    assert html.index("审批台（派差审批）", start) > start


def test_home_shows_report_progress_with_real_numbers(client, factory):
    data = factory()
    client.force_login(data.travelers[0])
    response = client.get(reverse("core:home"))
    progress = response.context["month_progress"]
    # 进度只看本人作为出差人员的报告：应完成 1 份、已完成 0 份。
    assert progress["total"] == 1
    assert progress["signed"] == 0
    assert progress["pending"] == 1


@pytest.mark.parametrize(
    "url_name, attr, role",
    [
        ("travel:mine", "initiator", None),
        ("travel:check", "checker", RoleCode.CHECKER),
        ("travel:approve-list", "leader", RoleCode.COST_LEADER),
        ("reports:mine", "initiator", None),
        ("core:notifications", "initiator", None),
        ("core:profile", "initiator", None),
        ("core:password-change", "initiator", None),
        ("core:workflow", "admin", None),
        ("core:employee-list", "admin", None),
        ("core:employee-create", "admin", None),
        ("core:employee-import", "admin", None),
        ("core:travel-levels", "admin", None),
        ("core:accounts", "admin", None),
        ("core:reviewers", "admin", None),
        ("core:audit-logs", "admin", None),
    ],
)
def test_pages_use_vertical_fill_layout(client, factory, url_name, attr, role):
    """列表与管理页统一使用页内填充容器，底部与左侧栏底部对齐。"""
    data = factory()
    user = getattr(data, attr)
    if role:
        grant(user, role)
    client.force_login(user)
    response = client.get(reverse(url_name))
    assert response.status_code == 200
    assert 'class="t-page-fill"' in response.content.decode()


def test_cost_staff_no_longer_auto_checks_business_management(client, factory):
    """审核员完全按类型配置派生，财务成本管理员不再自动兼任经营管理类审核员。"""
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    kind = TravelType.objects.create(code="BIZ_MGMT", name="经营管理", cost_department=data.cost)
    # 只把另一名审核员显式配置到该类型，财务成本管理员不在名单内。
    kind.checkers.add(data.checker)
    req = make_draft(data, kind=kind)
    grant(data.outsider, RoleCode.COST_STAFF)
    submit(req, data.initiator)
    assert check_tasks_for(data.checker).filter(request=req).exists()
    assert not check_tasks_for(data.outsider).filter(request=req).exists()


def test_type_checker_configuration_drives_check_tasks(client, factory):
    """只有显式配置到该出差类型的账号，才会收到该类单据的费用审核待办。"""
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    kind = TravelType.objects.create(code="BIZ_MGMT", name="经营管理", cost_department=data.cost)
    kind.checkers.add(data.outsider)
    req = make_draft(data, kind=kind)
    submit(req, data.initiator)
    assert check_tasks_for(data.outsider).filter(request=req).exists()

    client.force_login(data.outsider)
    assert client.get(reverse("travel:check")).status_code == 200
    client.post(reverse("travel:cost-approve", args=[req.pk]), {"comment": "同意"})
    req.refresh_from_db()
    assert req.status == Status.PENDING_APPROVAL

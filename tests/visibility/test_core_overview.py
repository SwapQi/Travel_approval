import re

import pytest
from django.urls import reverse

from apps.core.api import Role, RoleCode


def grant(user, code):
    user.roles.add(Role.objects.get(code=code))


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("admin", 200),
        ("cost_staff", 200),
        ("cost_leader", 403),
        ("checker", 403),
        ("system_admin", 403),
        ("initiator", 403),
    ],
)
def test_overview_page_permission_matrix(client, factory, role, expected):
    """事业部总览独立页面仅超级管理员与财务成本管理员可访问。"""
    data = factory()
    users = {
        "admin": data.admin,
        "cost_staff": data.outsider,
        "cost_leader": data.leader,
        "checker": data.checker,
        "system_admin": data.travelers[0],
        "initiator": data.initiator,
    }
    grants = {
        "cost_staff": RoleCode.COST_STAFF,
        "cost_leader": RoleCode.COST_LEADER,
        "checker": RoleCode.CHECKER,
        "system_admin": RoleCode.SYSTEM_ADMIN,
    }
    user = users[role]
    if role in grants:
        grant(user, grants[role])
    client.force_login(user)
    assert client.get(reverse("core:overview")).status_code == expected


@pytest.mark.parametrize(
    ("role", "all_scope", "entry"),
    [
        ("admin", True, True),
        ("cost_staff", True, True),
        ("cost_leader", False, False),
        ("checker", False, False),
        ("initiator", False, False),
    ],
)
def test_home_overview_module_by_role(client, factory, role, all_scope, entry):
    """工作台费用预览按角色区分事业部与本人部门口径，独立总览入口仅全量口径可见。"""
    data = factory()
    users = {
        "admin": data.admin,
        "cost_staff": data.outsider,
        "cost_leader": data.leader,
        "checker": data.checker,
        "initiator": data.initiator,
    }
    grants = {"cost_staff": RoleCode.COST_STAFF, "cost_leader": RoleCode.COST_LEADER}
    user = users[role]
    if role in grants:
        grant(user, grants[role])
    client.force_login(user)
    response = client.get(reverse("core:home"))
    html = response.content.decode()
    assert response.status_code == 200
    assert response.context["overview_scope"] == ("all" if all_scope else "department")
    assert ("事业部总览" in html) is all_scope
    assert ("本部门费用概览" in html) is (not all_scope)
    assert (f'href="{reverse("core:overview")}"' in html) is entry
    assert "最近的出差任务" not in html
    # 费用池预览与趋势图合并在一张切换卡，费用池面板在前且默认激活，趋势面板默认隐藏。
    assert 'data-switch-tab="pool"' in html
    assert 'data-switch-tab="trend"' in html
    assert re.search(r'class="t-switch-panel is-active"[^>]*data-switch-panel="pool"', html)
    assert re.search(r'data-switch-panel="trend"[^>]*hidden', html)
    # 旧的紧凑部门运行状态卡片已移除。
    assert "t-dashboard-pool-status" not in html
    assert "仅展示各部门运行状态" not in html
    # 「我的填报进度」卡片已从工作台底部删除，右侧栏的月度填报进度保留。
    main_html = html.split('<main class="t-core-main">', 1)[1].split(
        '<aside class="t-core-rail"', 1
    )[0]
    assert "t-dashboard-progress" not in main_html


def test_home_without_department_shows_empty_pool(client, factory):
    """未维护部门的账号看到空费用池，不回退到事业部全量数据。"""
    data = factory()
    data.initiator.department = None
    data.initiator.save()
    client.force_login(data.initiator)
    response = client.get(reverse("core:home"))
    assert response.status_code == 200
    assert response.context["overview_scope"] == "department"
    assert response.context["overview_pool_series"] == []
    assert "尚未配置部门费用池" in response.content.decode()
    assert 'aria-label="按部门切换费用池"' not in response.content.decode()


@pytest.mark.parametrize(
    "role",
    ["admin", "cost_staff", "cost_leader", "checker", "initiator"],
)
def test_mine_list_layout_available_to_all_roles(client, factory, role):
    """「我的出差申请」列表与底部对齐容器对所有角色可用。"""
    data = factory()
    users = {
        "admin": data.admin,
        "cost_staff": data.outsider,
        "cost_leader": data.leader,
        "checker": data.checker,
        "initiator": data.initiator,
    }
    grants = {"cost_staff": RoleCode.COST_STAFF, "cost_leader": RoleCode.COST_LEADER}
    user = users[role]
    if role in grants:
        grant(user, grants[role])
    client.force_login(user)
    response = client.get(reverse("travel:mine"))
    html = response.content.decode()
    assert response.status_code == 200
    assert "我发起的" in html
    assert "发起新的申请" in html
    assert "t-page-fill" in html


def test_overview_pool_uses_animated_tank_and_department_tabs(client, factory):
    """费用池为动画水池，可通过分段按钮切换部门。"""
    data = factory()
    grant(data.outsider, RoleCode.COST_STAFF)
    client.force_login(data.outsider)
    response = client.get(reverse("core:overview"))
    assert response.status_code == 200
    html = response.content.decode()
    assert 'role="tablist"' in html
    assert 'data-pool-tab="0"' in html
    assert "事业部汇总" in html
    assert 'id="overview-pool-tank"' in html
    assert 'id="overview-pool-fill"' in html
    assert 'id="overview-pool-data"' in html
    assert "已报销" in html and "在途预占" in html


def test_overview_merges_trend_and_pool_into_one_switch_card(client, factory):
    """趋势与费用池合并到同一张卡片，右上角切换控件在两者之间切换。"""
    data = factory()
    grant(data.outsider, RoleCode.COST_STAFF)
    client.force_login(data.outsider)
    response = client.get(reverse("core:overview"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "t-switch-card" in html
    for key in ["trend", "pool"]:
        assert f'data-switch-tab="{key}"' in html
        assert f'data-switch-panel="{key}"' in html
    assert "switch-panels.js" in html

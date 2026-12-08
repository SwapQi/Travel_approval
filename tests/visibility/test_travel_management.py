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
def test_management_page_permission_matrix(client, factory, role, expected):
    """单据管理仅向超级管理员与财务成本管理员开放。"""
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
    assert client.get(reverse("travel:management")).status_code == expected
    assert client.get(reverse("travel:management-export")).status_code == expected


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("admin", 200),
        ("cost_staff", 200),
        ("cost_leader", 403),
        ("initiator", 403),
    ],
)
def test_management_detail_permission_matrix(client, factory, role, expected):
    """管理端单据详情沿用同一守卫，非授权角色无法绕过列表直接访问。"""
    data = factory()
    users = {
        "admin": data.admin,
        "cost_staff": data.outsider,
        "cost_leader": data.leader,
        "initiator": data.initiator,
    }
    grants = {"cost_staff": RoleCode.COST_STAFF, "cost_leader": RoleCode.COST_LEADER}
    user = users[role]
    if role in grants:
        grant(user, grants[role])
    client.force_login(user)
    url = reverse("travel:management-detail", args=[data.req.pk])
    assert client.get(url).status_code == expected


def test_management_page_supports_tabs_and_filters(client, factory):
    """申请审批表与出差报告双页签、筛选栏与导出入口均可用。"""
    data = factory()
    grant(data.outsider, RoleCode.COST_STAFF)
    client.force_login(data.outsider)
    response = client.get(
        reverse("travel:management"),
        {
            "date_from": "2026-01-01",
            "date_to": "2026-12-31",
            "department": data.cost.pk,
            "project_name": "测试",
            "project_no": "P-",
        },
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert "出差申请审批表" in html
    assert "出差报告" in html
    assert "导出 Excel" in html
    assert 'name="department"' in html
    # 部门筛选口径为费用承担部门，下拉只列预算范围内部门。
    assert "费用承担部门" in html
    assert data.cost.name in html
    assert 'name="project_name"' in html
    assert 'name="project_no"' in html

    exported = client.get(reverse("travel:management-export"), {"project_name": "测试"})
    assert exported.status_code == 200
    assert exported["Content-Type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

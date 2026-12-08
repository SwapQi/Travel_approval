import pytest
from django.urls import reverse

from apps.core.api import Role, RoleCode
from apps.core.models import AuditLog


def grant(user, code):
    user.roles.add(Role.objects.get(code=code))


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("admin", 200),
        ("system_admin", 200),
        ("cost_staff", 403),
        ("cost_leader", 403),
        ("checker", 403),
        ("initiator", 403),
    ],
)
def test_reviewers_page_permission_matrix(client, factory, role, expected):
    """审批人配置只向超级管理员与系统管理员开放。"""
    data = factory()
    users = {
        "admin": data.admin,
        "system_admin": data.travelers[0],
        "cost_staff": data.outsider,
        "cost_leader": data.leader,
        "checker": data.checker,
        "initiator": data.initiator,
    }
    grants = {
        "system_admin": RoleCode.SYSTEM_ADMIN,
        "cost_staff": RoleCode.COST_STAFF,
        "cost_leader": RoleCode.COST_LEADER,
        "checker": RoleCode.CHECKER,
    }
    user = users[role]
    if role in grants:
        grant(user, grants[role])
    client.force_login(user)
    assert client.get(reverse("core:reviewers")).status_code == expected
    assert client.get(reverse("core:reviewer-search")).status_code == expected


def test_reviewers_page_lists_roles_and_current_lists(client, factory):
    """页面同时呈现五角色说明、按类型的审核员与按部门的领导名单。"""
    data = factory()
    client.force_login(data.admin)
    html = client.get(reverse("core:reviewers")).content.decode()
    assert "角色权限说明" in html
    assert "出差类型的费用审核员" in html
    assert "费用承担部门的领导" in html
    assert data.kind.name in html
    assert data.cost.name in html
    assert data.checker.display_name in html


def test_reviewer_add_and_remove_update_type_and_department(client, factory):
    """添加/移除同时作用于类型审核员和费用承担部门领导，并写入操作日志。"""
    data = factory()
    client.force_login(data.admin)

    client.post(
        reverse("core:reviewer-add"),
        {"scope": "type", "target": data.kind.pk, "user": data.outsider.pk},
    )
    assert data.kind.checkers.filter(pk=data.outsider.pk).exists()

    client.post(
        reverse("core:reviewer-add"),
        {"scope": "dept", "target": data.cost.pk, "user": data.outsider.pk},
    )
    assert data.cost.leaders.filter(pk=data.outsider.pk).exists()

    client.post(
        reverse("core:reviewer-remove"),
        {"scope": "type", "target": data.kind.pk, "user": data.outsider.pk},
    )
    assert not data.kind.checkers.filter(pk=data.outsider.pk).exists()

    client.post(
        reverse("core:reviewer-remove"),
        {"scope": "dept", "target": data.cost.pk, "user": data.outsider.pk},
    )
    assert not data.cost.leaders.filter(pk=data.outsider.pk).exists()

    actions = list(
        AuditLog.objects.filter(
            action__in=["core.reviewer.add", "core.reviewer.remove"]
        ).values_list("action", flat=True)
    )
    assert actions.count("core.reviewer.add") == 2
    assert actions.count("core.reviewer.remove") == 2


def test_reviewer_search_returns_candidates(client, factory):
    """搜索接口按工号精确返回候选，供添加浮层使用。"""
    data = factory()
    client.force_login(data.admin)
    response = client.get(reverse("core:reviewer-search"), {"q": data.outsider.username})
    assert response.status_code == 200
    results = response.json()["results"]
    assert any(item["pk"] == str(data.outsider.pk) for item in results)


def test_non_admin_cannot_modify_reviewers(client, factory):
    """非授权角色既打不开页面，也无法通过 POST 改动名单。"""
    data = factory()
    grant(data.outsider, RoleCode.COST_STAFF)
    client.force_login(data.outsider)
    response = client.post(
        reverse("core:reviewer-add"),
        {"scope": "type", "target": data.kind.pk, "user": data.outsider.pk},
    )
    assert response.status_code == 403
    assert not data.kind.checkers.filter(pk=data.outsider.pk).exists()

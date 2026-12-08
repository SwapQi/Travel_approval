import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from apps.core.api import Role, User
from apps.core.forms import EmployeeForm
from apps.core.models import AuditLog
from apps.core.services import create_employee, set_travel_level

pytestmark = pytest.mark.django_db


def make_admin():
    return User.objects.create(
        username="TEST-ADMIN", display_name="管理员", is_superuser=True, is_staff=True
    )


def make_staff(code="TEST-COST", role_code="COST_STAFF"):
    user = User.objects.create(username=code, display_name=code)
    role, _ = Role.objects.get_or_create(code=role_code, defaults={"name": role_code})
    user.roles.add(role)
    return user


def make_employee(code="010200004597", **kwargs):
    defaults = {"display_name": "测试员工", "eligible_traveler": True}
    defaults.update(kwargs)
    return User.objects.create(username=code, **defaults)


# ---------------------------------------------------------------------------
# 页面角色断言（AGENTS.md：每次新增页面必须加角色断言）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url_name",
    ["core:employee-list", "core:employee-create", "core:employee-import"],
)
def test_employee_pages_superuser_only(client, url_name):
    admin = make_admin()
    cost = make_staff()
    system = make_staff("TEST-SYS", "SYSTEM_ADMIN")

    client.force_login(cost)
    assert client.get(reverse(url_name)).status_code == 403
    client.force_login(system)
    assert client.get(reverse(url_name)).status_code == 403
    client.force_login(admin)
    assert client.get(reverse(url_name)).status_code == 200


@pytest.mark.parametrize(
    "url_name,allowed",
    [
        ("core:travel-levels", {"superuser", "cost"}),
        ("core:audit-logs", {"superuser", "system"}),
        ("core:accounts", {"superuser", "system"}),
        ("core:reviewers", {"superuser", "system"}),
        ("core:workflow", {"superuser"}),
    ],
)
def test_admin_page_role_matrix(client, url_name, allowed):
    admin = make_admin()
    cost = make_staff()
    system = make_staff("TEST-SYS", "SYSTEM_ADMIN")
    normal = make_employee("TEST-NORMAL")

    client.force_login(normal)
    assert client.get(reverse(url_name)).status_code == 403
    client.force_login(cost)
    expected = 200 if "cost" in allowed else 403
    assert client.get(reverse(url_name)).status_code == expected
    client.force_login(system)
    expected = 200 if "system" in allowed else 403
    assert client.get(reverse(url_name)).status_code == expected
    client.force_login(admin)
    assert client.get(reverse(url_name)).status_code == 200


# ---------------------------------------------------------------------------
# 员工 CRUD
# ---------------------------------------------------------------------------


def test_employee_create_sets_code_password_and_flag(client):
    admin = make_admin()
    client.force_login(admin)
    response = client.post(
        reverse("core:employee-create"),
        {
            "username": "010200004597",
            "display_name": "测试员工",
            "position": "专员",
            "travel_level": "B",
            "eligible_traveler": "on",
            "is_active": "on",
        },
    )
    assert response.status_code == 302
    user = User.objects.get(username="010200004597")
    assert user.check_password("010200004597")
    assert user.must_change_password
    log = AuditLog.objects.filter(action="core.employee.create").latest("pk")
    assert log.detail["target"] == "010200004597"
    assert log.detail["before"] is None


def test_employee_edit_writes_before_after_audit(client):
    admin = make_admin()
    employee = make_employee(travel_level="C")
    client.force_login(admin)
    response = client.post(
        reverse("core:employee-edit", args=[employee.pk]),
        {
            "username": employee.username,
            "display_name": "改名员工",
            "position": "",
            "travel_level": "A",
            "eligible_traveler": "on",
            "is_active": "on",
        },
    )
    assert response.status_code == 302
    employee.refresh_from_db()
    assert employee.display_name == "改名员工"
    assert employee.travel_level == "A"
    log = AuditLog.objects.filter(action="core.employee.update").latest("pk")
    assert log.detail["before"]["display_name"] == "测试员工"
    assert log.detail["after"]["display_name"] == "改名员工"
    assert log.detail["before"]["travel_level"] == "C"
    assert log.detail["after"]["travel_level"] == "A"


def test_employee_delete_blocks_related_request(client):
    from datetime import date

    from apps.core.api import Department, TravelRequest, TravelType

    admin = make_admin()
    employee = make_employee()
    dept = Department.objects.create(code="TEST-D", name="测试部门")
    cost = Department.objects.create(code="TEST-C", name="测试费用部门")
    kind = TravelType.objects.create(code="TEST-TYPE", name="测试类型", cost_department=cost)
    TravelRequest.objects.create(
        initiator=employee,
        initiator_department=dept,
        contact_name="联系人",
        travel_type=kind,
        cost_department=cost,
        starts_on=date(2026, 11, 1),
        ends_on=date(2026, 11, 2),
    )
    client.force_login(admin)
    response = client.post(reverse("core:employee-delete", args=[employee.pk]))
    assert response.status_code == 302
    assert User.objects.filter(pk=employee.pk).exists()
    assert AuditLog.objects.filter(action="core.employee.delete").count() == 0


def test_employee_reset_password_restores_code_and_flag(client):
    admin = make_admin()
    employee = make_employee()
    employee.set_password("changed-secret")
    employee.must_change_password = False
    employee.save(update_fields=["password", "must_change_password"])
    client.force_login(admin)
    response = client.post(reverse("core:employee-reset-password", args=[employee.pk]))
    assert response.status_code == 302
    employee.refresh_from_db()
    assert employee.check_password(employee.username)
    assert employee.must_change_password
    log = AuditLog.objects.filter(action="core.employee.reset-password").latest("pk")
    assert log.actor == admin
    assert log.detail["target"] == employee.username


def test_employee_reset_password_superuser_only(client):
    make_admin()
    employee = make_employee()
    cost = make_staff()
    client.force_login(cost)
    response = client.post(reverse("core:employee-reset-password", args=[employee.pk]))
    assert response.status_code == 403
    employee.refresh_from_db()
    assert not employee.must_change_password


def test_employee_delete_success_and_audit(client):
    admin = make_admin()
    employee = make_employee("010200004598")
    client.force_login(admin)
    response = client.post(reverse("core:employee-delete", args=[employee.pk]))
    assert response.status_code == 302
    assert not User.objects.filter(pk=employee.pk).exists()
    log = AuditLog.objects.filter(action="core.employee.delete").latest("pk")
    assert log.detail["target"] == "010200004598"


# ---------------------------------------------------------------------------
# 出差级别维护（财务预算管理员 COST_STAFF）
# ---------------------------------------------------------------------------


def test_travel_level_save_by_cost_staff(client):
    make_admin()
    cost = make_staff()
    employee = make_employee(travel_level="C")
    client.force_login(cost)
    response = client.post(
        reverse("core:travel-level-save", args=[employee.pk]), {"travel_level": "B"}
    )
    assert response.status_code == 302
    employee.refresh_from_db()
    assert employee.travel_level == "B"
    log = AuditLog.objects.filter(action="core.employee.level").latest("pk")
    assert log.actor == cost
    assert log.detail["before"]["travel_level"] == "C"
    assert log.detail["after"]["travel_level"] == "B"


def test_travel_level_save_rejects_invalid_level(client):
    make_admin()
    cost = make_staff()
    employee = make_employee(travel_level="C")
    client.force_login(cost)
    response = client.post(
        reverse("core:travel-level-save", args=[employee.pk]), {"travel_level": "D"}
    )
    assert response.status_code == 302
    employee.refresh_from_db()
    assert employee.travel_level == "C"
    assert not AuditLog.objects.filter(action="core.employee.level").exists()


def test_set_travel_level_service_denies_others():
    make_admin()
    employee = make_employee(travel_level="C")
    outsider = make_employee("TEST-OUTSIDER")
    with pytest.raises(PermissionDenied):
        set_travel_level(employee, "A", outsider)
    employee.refresh_from_db()
    assert employee.travel_level == "C"


# ---------------------------------------------------------------------------
# 首登强制改密
# ---------------------------------------------------------------------------


def test_must_change_password_redirects_everywhere(client):
    employee = make_employee()
    employee.set_password(employee.username)
    employee.must_change_password = True
    employee.save(update_fields=["password", "must_change_password"])
    client.force_login(employee)
    response = client.get(reverse("core:home"))
    assert response.status_code == 302
    assert response.url == reverse("core:password-change")
    assert client.get(reverse("travel:mine")).status_code == 302


def test_password_change_clears_flag(client):
    employee = make_employee()
    employee.set_password(employee.username)
    employee.must_change_password = True
    employee.save(update_fields=["password", "must_change_password"])
    client.force_login(employee)
    response = client.post(
        reverse("core:password-change"),
        {
            "old_password": employee.username,
            "new_password1": "Brand-New-Pass-1",
            "new_password2": "Brand-New-Pass-1",
        },
    )
    assert response.status_code == 302
    employee.refresh_from_db()
    assert not employee.must_change_password
    assert employee.check_password("Brand-New-Pass-1")
    assert client.get(reverse("core:home")).status_code == 200


def test_create_employee_service_sets_password_not_in_form():
    admin = make_admin()
    form = EmployeeForm(
        data={
            "username": "010200004599",
            "display_name": "服务层员工",
            "position": "",
            "travel_level": "A",
            "eligible_traveler": "on",
            "is_active": "on",
        }
    )
    assert form.is_valid(), form.errors
    user = create_employee(form, admin)
    assert user.check_password("010200004599")
    assert user.must_change_password


def test_employee_list_search_matches_code_or_name(client):
    admin = make_admin()
    make_employee("010200004597", display_name="张测试")
    make_employee("010200004598", display_name="李四")
    client.force_login(admin)
    response = client.get(reverse("core:employee-list"), {"q": "010200004598"})
    assert response.status_code == 200
    assert b"010200004598" in response.content
    assert b"010200004597" not in response.content
    response = client.get(reverse("core:employee-list"), {"q": "张测"})
    assert b"010200004597" in response.content

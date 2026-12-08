import io

import pytest
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from openpyxl import Workbook

from apps.core.api import BusinessRuleError, User
from apps.core.services import import_employees


def employee_rows(codes=("010200004597",), names=("测试员工",), levels=("B",), rows_extra=()):
    rows = [("员工编码", "姓名", "职位", "二级组织", "三级组织", "出差级别")]
    for index, code in enumerate(codes):
        rows.append((code, names[index], "测试职位", "维保事业部", "测试三级组织", levels[index]))
    rows.extend(rows_extra)
    return rows


def employee_file(rows):
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return buffer


def make_admin(db):
    return User.objects.create(
        username="TEST-ADMIN", display_name="管理员", is_superuser=True, is_staff=True
    )


@pytest.mark.django_db
def test_import_creates_account_with_employee_code_password(db):
    admin = make_admin(db)
    result = import_employees(employee_file(employee_rows()), admin)
    assert (result["total"], result["created"], result["updated"], len(result["skipped"])) == (
        1,
        1,
        0,
        0,
    )
    user = User.objects.get(username="010200004597")
    assert user.display_name == "测试员工"
    assert user.travel_level == "B"
    assert user.eligible_traveler  # 业务口径：导入员工默认全部可填报
    assert user.must_change_password  # 首登强制改密
    assert user.check_password("010200004597")  # 初始密码=工号


@pytest.mark.django_db
def test_import_updates_existing_account_and_keeps_changed_password(db):
    admin = make_admin(db)
    import_employees(employee_file(employee_rows()), admin)
    user = User.objects.get(username="010200004597")
    user.must_change_password = False
    user.set_password("changed-secret")
    user.save(update_fields=["password", "must_change_password"])
    import_employees(employee_file(employee_rows(levels=("A",), names=("改名员工",))), admin)
    user.refresh_from_db()
    assert user.display_name == "改名员工"
    assert user.travel_level == "A"
    assert user.check_password("changed-secret")  # 已改密账号不被重置
    import_employees(employee_file(employee_rows(names=("再次更新",))), admin)
    user.refresh_from_db()
    assert user.display_name == "再次更新"
    assert user.check_password("changed-secret")  # 已改密账号后续导入也不重置


@pytest.mark.django_db
def test_import_deduplicates_and_reports_skipped_rows(db):
    admin = make_admin(db)
    rows = employee_rows(
        rows_extra=(
            ("010200004597", "重复工号", "职位", "", "", "A"),
            ("not-numeric", "编码非数字", "职位", "", "", "B"),
            ("010200004598", "缺级别也有效", "职位", "", "", ""),
            ("010200004599", "级别非法", "职位", "", "", "D"),
        )
    )
    result = import_employees(employee_file(rows), admin)
    assert result["created"] == 2
    reasons = {item["reason"] for item in result["skipped"]}
    assert any("重复" in reason for reason in reasons)
    assert any("纯数字" in reason for reason in reasons)
    assert any("D" in reason for reason in reasons)
    assert User.objects.filter(username="010200004597").count() == 1


@pytest.mark.django_db
def test_import_creates_departments_from_org_columns(db):
    from apps.core.api import Department

    admin = make_admin(db)
    import_employees(employee_file(employee_rows()), admin)
    user = User.objects.get(username="010200004597")
    assert user.department.name == "测试三级组织"
    assert user.department.parent.name == "维保事业部"
    assert Department.objects.filter(code="WEIBAO-HQ").exists()


@pytest.mark.django_db
def test_import_links_second_level_below_root(db):
    admin = make_admin(db)
    rows = [
        ("员工编码", "姓名", "职位", "二级组织", "三级组织", "出差级别"),
        ("010200004600", "三级员工", "工程师", "项目管理部", "城轨项目管理组", "B"),
    ]
    import_employees(employee_file(rows), admin)
    user = User.objects.get(username="010200004600")
    assert user.department.name == "城轨项目管理组"
    assert user.department.parent.name == "项目管理部"
    assert user.department.parent.parent.name == "维保事业部"


@pytest.mark.django_db
def test_import_requires_superuser(db):
    make_admin(db)
    actor = User.objects.create(username="TEST-NORMAL")
    with pytest.raises(PermissionDenied):
        import_employees(employee_file(employee_rows()), actor)
    assert not User.objects.filter(username="010200004597").exists()


@pytest.mark.django_db
def test_import_rejects_missing_headers(db):
    admin = make_admin(db)
    workbook = Workbook()
    workbook.active.append(("工号", "名称"))
    workbook.active.append(("010200004597", "测试"))
    buffer = io.BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    with pytest.raises(BusinessRuleError):
        import_employees(buffer, admin)


@pytest.mark.django_db
def test_import_writes_audit_log(db):
    from apps.core.models import AuditLog

    admin = make_admin(db)
    import_employees(employee_file(employee_rows()), admin)
    log = AuditLog.objects.filter(action="core.employee.import").latest("pk")
    assert log.actor == admin
    assert log.detail["created"] == 1


@pytest.mark.django_db
def test_management_command_imports(tmp_path, db):
    make_admin(db)
    path = tmp_path / "employees.xlsx"
    workbook = Workbook()
    for row in employee_rows():
        workbook.active.append(row)
    workbook.save(path)
    call_command("import_employees", str(path))
    assert User.objects.filter(username="010200004597").exists()

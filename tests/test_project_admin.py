"""项目管理：财务预算管理员维护项目号与项目名称对照。"""

import pytest
from django.urls import reverse

from apps.core.api import Role, RoleCode
from apps.travel.models import ProjectReference


def grant(user, code):
    user.roles.add(Role.objects.get(code=code))


@pytest.fixture
def staff(factory):
    """返回工厂数据，并把 outsider 授予财务预算管理员角色。"""
    data = factory()
    grant(data.outsider, RoleCode.COST_STAFF)
    return data


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("who", "expected"),
    [("admin", 200), ("outsider", 200), ("initiator", 403)],
)
def test_projects_page_permission(client, staff, who, expected):
    client.force_login(getattr(staff, who))
    assert client.get(reverse("travel:projects")).status_code == expected


@pytest.mark.django_db
def test_projects_page_lists_all_references(client, staff):
    ProjectReference.objects.create(project_no="TEST-P1", project_name="测试项目一")
    ProjectReference.objects.create(project_no="TEST-P2", project_name="测试项目二")
    client.force_login(staff.outsider)
    html = client.get(reverse("travel:projects")).content.decode()
    assert "TEST-P1" in html
    assert "测试项目一" in html
    assert "TEST-P2" in html
    assert "测试项目二" in html


@pytest.mark.django_db
def test_projects_bulk_add(client, staff):
    client.force_login(staff.outsider)
    response = client.post(
        reverse("travel:projects"),
        {
            "action": "add",
            "project_no": ["TEST-N1", "TEST-N2"],
            "project_name": ["批量项目一", "批量项目二"],
        },
    )
    assert response.status_code == 302
    assert ProjectReference.objects.get(project_no="TEST-N1").project_name == "批量项目一"
    assert ProjectReference.objects.get(project_no="TEST-N2").project_name == "批量项目二"


@pytest.mark.django_db
def test_projects_reject_duplicate_in_database(client, staff):
    ProjectReference.objects.create(project_no="TEST-NEW", project_name="新项目")
    client.force_login(staff.outsider)
    response = client.post(
        reverse("travel:projects"),
        {"action": "add", "project_no": ["TEST-NEW"], "project_name": ["重复项目"]},
    )
    assert response.status_code == 200
    html = response.content.decode()
    assert "已存在" in html
    assert "data-project-open-modal" in html
    assert ProjectReference.objects.filter(project_no="TEST-NEW").count() == 1
    assert ProjectReference.objects.get(project_no="TEST-NEW").project_name == "新项目"


@pytest.mark.django_db
def test_projects_reject_duplicate_within_batch(client, staff):
    client.force_login(staff.outsider)
    response = client.post(
        reverse("travel:projects"),
        {
            "action": "add",
            "project_no": ["TEST-SAME", "test-same"],
            "project_name": ["同名项目一", "同名项目二"],
        },
    )
    assert response.status_code == 200
    assert "已存在" in response.content.decode()
    assert not ProjectReference.objects.filter(project_no__iexact="TEST-SAME").exists()


@pytest.mark.django_db
def test_projects_remove(client, staff):
    project = ProjectReference.objects.create(project_no="TEST-DEL", project_name="待删项目")
    client.force_login(staff.outsider)
    response = client.post(
        reverse("travel:projects"), {"action": "remove", "project_id": project.pk}
    )
    assert response.status_code == 302
    assert not ProjectReference.objects.filter(pk=project.pk).exists()

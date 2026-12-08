"""出差人员搜索选择组件：候选接口权限、匹配规则与页面集成。"""

import json

import pytest
from django.urls import reverse

from apps.core.api import Department, User, WorkflowMode

pytestmark = pytest.mark.django_db


def make_dept(code, name, *, in_scope=True):
    return Department.objects.create(code=code, name=name, in_scope=in_scope)


def make_user(code, name, *, department=None, **kwargs):
    return User.objects.create(username=code, display_name=name, department=department, **kwargs)


def search(client, query):
    response = client.get(reverse("travel:traveler-search"), {"q": query})
    assert response.status_code == 200
    return json.loads(response.content)["results"]


def test_traveler_search_requires_login(client):
    response = client.get(reverse("travel:traveler-search"), {"q": "张"})
    assert response.status_code == 302


def test_traveler_search_rejects_out_of_scope_or_departmentless(client, factory):
    factory()
    out_scope_dept = make_dept("TEST-OUT", "范围外部门", in_scope=False)
    out_user = make_user("TEST-OUT-USER", "范围外人员", department=out_scope_dept)
    no_dept_user = make_user("TEST-NODEPT", "无部门人员")
    client.force_login(out_user)
    assert client.get(reverse("travel:traveler-search"), {"q": "张"}).status_code == 403
    client.force_login(no_dept_user)
    assert client.get(reverse("travel:traveler-search"), {"q": "张"}).status_code == 403


def test_traveler_search_name_fuzzy_and_code_exact(client, factory):
    data = factory()
    client.force_login(data.initiator)
    make_user("EMP-1001", "张伟", department=data.dept, eligible_traveler=True)
    make_user("EMP-1002", "张三丰", department=data.dept, eligible_traveler=True)
    make_user("EMP-1003", "李四", department=data.dept, eligible_traveler=True)

    # 姓名模糊搜索：命中所有包含关键字的人员
    results = search(client, "张")
    assert {item["code"] for item in results} == {"EMP-1001", "EMP-1002"}

    # 工号精确搜索：完整工号才命中，并返回统一格式标签
    results = search(client, "EMP-1001")
    assert [item["code"] for item in results] == ["EMP-1001"]
    result = results[0]
    assert result["name"] == "张伟"
    assert result["label"] == "张伟 · EMP-1001 · 测试发起部门 · 未维护岗位"

    # 工号片段不做模糊匹配
    assert search(client, "EMP-10") == []


def test_traveler_search_exact_code_match_first(client, factory):
    data = factory()
    client.force_login(data.initiator)
    make_user("EMP-2001", "张三", department=data.dept, eligible_traveler=True)
    # 姓名中恰好包含他人工号的员工，验证精确命中排序在前。
    make_user("EMP-2002", "EMP-2001培训专员", department=data.dept, eligible_traveler=True)

    results = search(client, "EMP-2001")
    assert [item["code"] for item in results] == ["EMP-2001", "EMP-2002"]


def test_traveler_search_excludes_ineligible_or_out_of_scope(client, factory):
    data = factory()
    client.force_login(data.initiator)
    make_user("EMP-3001", "王五", department=data.dept, eligible_traveler=True)
    make_user("EMP-3002", "王六", department=data.dept, eligible_traveler=False)
    out_dept = make_dept("TEST-OUT2", "范围外部门二", in_scope=False)
    make_user("EMP-3003", "王七", department=out_dept, eligible_traveler=True)
    make_user("EMP-3004", "王八", department=data.dept, eligible_traveler=True, is_active=False)

    results = search(client, "王")
    assert [item["code"] for item in results] == ["EMP-3001"]


def test_traveler_search_empty_query_returns_default_candidates(client, factory):
    data = factory()
    client.force_login(data.initiator)
    # 点击输入框直接展开默认候选，不再要求先输入关键字。
    results = search(client, "")
    assert {item["code"] for item in results} == {"TEST-TRAVELER-0", "TEST-TRAVELER-1"}
    assert search(client, "   ") == results


def test_application_page_renders_search_picker(client, factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    client.force_login(data.initiator)
    page = client.get(reverse("travel:create"))
    assert page.status_code == 200
    content = page.content.decode()
    assert "data-traveler-picker" in content
    assert "姓名模糊搜索 / 工号精确搜索" in content
    assert reverse("travel:traveler-search") in content
    # 员工库不再全量渲染为下拉选项
    assert data.travelers[0].username.encode() not in page.content


def test_edit_page_renders_only_selected_traveler(client, factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    client.force_login(data.initiator)
    unselected = make_user("EMP-9001", "赵六", department=data.dept, eligible_traveler=True)
    page = client.get(reverse("travel:edit", args=[data.req.pk]))
    assert page.status_code == 200
    content = page.content.decode()
    # 已填写的出差人员作为已选项渲染
    assert data.travelers[0].username in content
    assert unselected.username not in content

from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.budget.models import BudgetPool
from apps.core.api import Traveler, TravelRequest, WorkflowMode
from apps.travel.services import submit


@pytest.mark.django_db
def test_dashboard_shows_own_request_and_assigned_checker_task(client, factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    data.req.project_name = "内部检修任务"
    data.req.save()
    submit(data.req, data.initiator)
    BudgetPool.objects.create(department=data.dept, total_budget=Decimal("10000.00"))
    BudgetPool.objects.create(department=data.cost, total_budget=Decimal("20000.00"))

    client.force_login(data.initiator)
    response = client.get(reverse("core:home"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "t-dashboard-metrics-personal" in html
    # 普通员工只看本人所属部门的费用池，费用池预览默认在前，不出现按部门切换标签。
    assert response.context["overview_scope"] == "department"
    assert "本部门费用概览" in html
    assert 'data-switch-tab="pool"' in html
    assert 'data-switch-panel="trend"' in html
    assert 'aria-label="按部门切换费用池"' not in html
    series = response.context["overview_pool_series"]
    assert [row["name"] for row in series] == [data.dept.name]
    assert data.cost.name not in html
    assert response.context["my_request_count"] == 1
    assert response.context["task_count"] == 0

    client.force_login(data.checker)
    response = client.get(reverse("core:home"))
    assert response.status_code == 200
    assert response.context["task_count"] == 1
    task = response.context["tasks"][0]
    assert task["url"] == reverse("travel:detail", args=[data.req.pk])
    # 审批类待办统一展示「日期 · 出差牵头人」，不再展示项目名称。
    assert task["kind"] == "approve"
    assert task["label"] == "待我审批"
    assert task["date"] == data.req.starts_on
    assert task["title"] == "TEST-INITIATOR"

    client.force_login(data.outsider)
    response = client.get(reverse("core:home"))
    assert response.status_code == 200
    assert "内部检修任务" not in response.content.decode()
    assert response.context["my_request_count"] == 0
    assert response.context["task_count"] == 0


@pytest.mark.django_db
def test_dashboard_marks_pool_as_warning_below_threshold(client, factory):
    data = factory(approved=False)
    BudgetPool.objects.create(
        department=data.dept,
        total_budget=Decimal("100000.00"),
        spent_amount=Decimal("85000.00"),
    )

    client.force_login(data.initiator)
    response = client.get(reverse("core:home"))

    assert response.status_code == 200
    html = response.content.decode()
    assert "t-pool-tank is-warning" in html
    assert "水位预警" in html


@pytest.mark.django_db
def test_dashboard_excludes_future_requests_from_current_month(client, factory):
    data = factory(approved=False)
    TravelRequest.objects.filter(pk=data.req.pk).update(
        created_at=timezone.now() + timedelta(days=32)
    )

    client.force_login(data.initiator)
    response = client.get(reverse("core:home"))

    assert response.status_code == 200
    assert response.context["month_requests"] == 0


@pytest.mark.django_db
def test_dashboard_counts_all_tasks_but_only_displays_six(client, factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    for index in range(7):
        req = TravelRequest.objects.create(
            initiator=data.initiator,
            initiator_department=data.dept,
            contact_name="测试联系人",
            travel_type=data.kind,
            starts_on=data.req.starts_on,
            ends_on=data.req.ends_on,
            project_name=f"待审核任务 {index}",
        )
        for person in data.travelers:
            Traveler.objects.create(
                request=req,
                user=person,
                employee_code=person.username,
                name=person.display_name,
            )
        submit(req, data.initiator)

    client.force_login(data.checker)
    response = client.get(reverse("core:home"))

    assert response.status_code == 200
    assert response.context["task_count"] == 7
    assert len(response.context["tasks"]) == 6

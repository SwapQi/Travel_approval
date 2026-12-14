from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.core.api import City, Status, TravelRequest, WorkflowMode
from apps.travel.services import start_change


def payload(data, *, action="save"):
    return {
        "contact_name": "出差联系人",
        "contact_phone": "13800138000",
        "departure_city": str(City.objects.get(name="北京").pk),
        "travel_type": str(data.kind.pk),
        "project_name": "试验项目",
        "project_no": "P-001",
        "task_source": "客户委托",
        "objectives": "现场排查并形成结果",
        "itineraries-TOTAL_FORMS": "1",
        "itineraries-INITIAL_FORMS": "0",
        "itineraries-MIN_NUM_FORMS": "1",
        "itineraries-MAX_NUM_FORMS": "1000",
        "itineraries-0-from_city": str(City.objects.get(name="北京").pk),
        "itineraries-0-to_city": str(City.objects.get(name="北京").pk),
        "itineraries-0-starts_on": "2026-12-01",
        "itineraries-0-ends_on": "2026-12-02",
        "itineraries-0-task": "现场工作",
        "travelers-TOTAL_FORMS": "1",
        "travelers-INITIAL_FORMS": "0",
        "travelers-MIN_NUM_FORMS": "1",
        "travelers-MAX_NUM_FORMS": "1000",
        "travelers-0-user": str(data.travelers[0].pk),
        "travelers-0-assignment": "现场负责人",
        "action": action,
    }


@pytest.mark.django_db
def test_application_create_and_submit(client, factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    client.force_login(data.initiator)
    page = client.get(reverse("travel:create"))
    assert page.status_code == 200
    assert b"travel-type-options" in page.content
    html = page.content.decode()
    assert "t-travel-application" in html
    assert "t-fill-card" in html
    assert "t-travel-estimate-field" in html
    assert "t-travel-estimate-total" in html
    assert "草稿保存在服务器" not in html
    assert html.index("出差人员") < html.index("交通费（单人往返，元）")
    # 新建进入「出差任务审批表」时展示填写前须知弹窗。
    assert "application-intro-modal" in html
    assert "填写出差申请任务审批表前须知" in html
    assert "我已确认" in html
    before = TravelRequest.objects.count()
    response = client.post(reverse("travel:create"), payload(data, action="submit"))
    assert response.status_code == 302
    assert TravelRequest.objects.count() == before + 1
    req = TravelRequest.objects.order_by("-created_at").first()
    assert req.status == Status.PENDING_COST_APPROVAL
    assert req.request_no
    # 起止日期由行程自动汇总，无需在表单单独填写。
    assert str(req.starts_on) == "2026-12-01"
    assert str(req.ends_on) == "2026-12-02"
    assert req.departure_city.name == "北京"
    assert list(req.itineraries.values_list("to_city__name", flat=True)) == ["北京"]
    traveler = req.travelers.get()
    assert traveler.employee_code == data.travelers[0].username
    assert traveler.name == data.travelers[0].display_name


@pytest.mark.django_db
def test_application_edit_replaces_rows_and_rejects_other_initiator(client, factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    client.force_login(data.initiator)
    response = client.post(reverse("travel:create"), payload(data))
    assert response.status_code == 302
    req = TravelRequest.objects.order_by("-created_at").first()
    assert req.status == Status.DRAFT
    edit_url = reverse("travel:edit", args=[req.pk])
    assert client.get(edit_url).status_code == 200
    old_stop = req.itineraries.get()
    old_person = req.travelers.get()
    values = payload(data)
    values.update(
        {
            "itineraries-TOTAL_FORMS": "2",
            "itineraries-INITIAL_FORMS": "1",
            "itineraries-0-id": str(old_stop.pk),
            "itineraries-0-DELETE": "on",
            "itineraries-1-from_city": str(City.objects.get(name="北京").pk),
            "itineraries-1-to_city": str(City.objects.get(name="上海").pk),
            "itineraries-1-starts_on": "2026-12-03",
            "itineraries-1-ends_on": "2026-12-05",
            "itineraries-1-task": "现场验收",
            "travelers-TOTAL_FORMS": "2",
            "travelers-INITIAL_FORMS": "1",
            "travelers-0-id": str(old_person.pk),
            "travelers-0-DELETE": "on",
            "travelers-1-user": str(data.travelers[1].pk),
            "travelers-1-assignment": "验收",
        }
    )
    assert client.post(edit_url, values).status_code == 302
    assert list(req.itineraries.values_list("to_city__name", flat=True)) == ["上海"]
    assert list(req.travelers.values_list("user_id", flat=True)) == [data.travelers[1].pk]
    client.force_login(data.outsider)
    assert client.get(edit_url).status_code == 403
    assert client.post(edit_url, values).status_code == 403


@pytest.mark.django_db
def test_invalid_application_does_not_create_partial_rows(client, factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    client.force_login(data.initiator)
    before = TravelRequest.objects.count()
    values = payload(data)
    values["itineraries-0-starts_on"] = "2026-12-05"
    values["itineraries-0-ends_on"] = "2026-12-01"
    response = client.post(reverse("travel:create"), values)
    assert response.status_code == 200
    assert "离开日期不能早于出发日期" in response.content.decode()
    assert "application-intro-modal" not in response.content.decode()
    assert TravelRequest.objects.count() == before


@pytest.mark.django_db
def test_submission_failure_rolls_back_new_application(client, factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    data.kind.checkers.clear()
    client.force_login(data.initiator)
    before = TravelRequest.objects.count()
    response = client.post(reverse("travel:create"), payload(data, action="submit"))
    assert response.status_code == 200
    assert "尚未配置有效费用审核员" in response.content.decode()
    assert TravelRequest.objects.count() == before


@pytest.mark.django_db
def test_my_requests_lists_recent_three_months_with_create_button(client, factory):
    """我的出差申请只展示近 3 个月单据，右上角可发起新申请。"""
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    draft = data.req
    stale = TravelRequest.objects.create(
        initiator=data.initiator,
        initiator_department=data.dept,
        contact_name="旧联系人",
        travel_type=data.kind,
        starts_on=draft.starts_on,
        ends_on=draft.ends_on,
    )
    TravelRequest.objects.filter(pk=stale.pk).update(created_at=timezone.now() - timedelta(days=91))
    client.force_login(data.initiator)
    html = client.get(reverse("travel:mine")).content.decode()
    assert reverse("travel:create") in html
    assert "发起新的申请" in html
    assert reverse("travel:edit", args=[draft.pk]) in html
    assert "继续填写" in html
    assert reverse("travel:detail", args=[stale.pk]) not in html


@pytest.mark.django_db
def test_my_requests_read_only_after_approved(client, factory):
    """已通过的申请单在列表页只读，修改走详情页申请变更。"""
    data = factory()
    assert data.req.status == Status.REPORTING
    client.force_login(data.initiator)
    html = client.get(reverse("travel:mine")).content.decode()
    assert reverse("travel:detail", args=[data.req.pk]) in html
    assert reverse("travel:edit", args=[data.req.pk]) not in html
    assert reverse("travel:change-edit", args=[data.req.pk]) not in html


@pytest.mark.django_db
def test_my_requests_changing_row_links_to_change_edit(client, factory):
    """变更中的单据在列表页可直接继续变更。"""
    data = factory()
    start_change(data.req, data.initiator, "列表继续变更")
    client.force_login(data.initiator)
    html = client.get(reverse("travel:mine")).content.decode()
    assert reverse("travel:change-edit", args=[data.req.pk]) in html
    assert "继续变更" in html

from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from apps.budget.models import TravelStandard
from apps.core.api import (
    AlreadyHandled,
    BusinessRuleError,
    City,
    Itinerary,
    Status,
    TravelRequest,
    User,
    WorkflowMode,
    withdraw_request,
)
from apps.core.models import ProcessLog
from apps.reports.api import submit_report
from apps.reports.models import ReportStatus
from apps.travel.models import CheckTask, CheckTaskStatus
from apps.travel.services import cancel, start_change, submit

CONTENT = {"location": "测试地点", "matters": "完成测试任务", "eas_amount": "125.50"}


def add_itinerary(req):
    city = City.objects.get_or_create(name="北京")[0]
    # 已审批单据的出发城市走变更流程修改，测试里直接写入以构造基准数据。
    TravelRequest.objects.filter(pk=req.pk).update(departure_city=city)
    req.departure_city = city
    Itinerary.objects.bulk_create(
        [
            Itinerary(
                request=req,
                starts_on=req.starts_on,
                ends_on=req.ends_on,
                from_city=city,
                to_city=city,
                task="现场工作",
            )
        ]
    )


def current_people(req):
    return list(req.travelers.filter(removed_at__isnull=True).order_by("employee_code"))


def change_payload(req, *, existing, new_users=(), action="submit-change"):
    """构造变更页 POST 数据；existing 为原人员行，new_users 为新增人员。"""
    itineraries = list(req.itineraries.order_by("starts_on"))
    total = len(existing) + len(new_users)
    values = {
        "contact_name": "出差联系人",
        "contact_phone": "13800138000",
        "departure_city": str(req.departure_city_id),
        "travel_type": str(req.travel_type_id),
        "starts_on": req.starts_on.isoformat(),
        "ends_on": req.ends_on.isoformat(),
        "project_name": "试验项目",
        "project_no": "P-001",
        "task_source": "客户委托",
        "objectives": "现场排查并形成结果",
        "change_reason": "测试变更",
        "itineraries-TOTAL_FORMS": str(len(itineraries)),
        "itineraries-INITIAL_FORMS": str(len(itineraries)),
        "itineraries-MIN_NUM_FORMS": "1",
        "itineraries-MAX_NUM_FORMS": "1000",
        "travelers-TOTAL_FORMS": str(total),
        "travelers-INITIAL_FORMS": str(len(existing)),
        "travelers-MIN_NUM_FORMS": "1",
        "travelers-MAX_NUM_FORMS": "1000",
        "action": action,
    }
    for index, segment in enumerate(itineraries):
        values[f"itineraries-{index}-id"] = str(segment.pk)
        values[f"itineraries-{index}-from_city"] = str(segment.from_city_id)
        values[f"itineraries-{index}-to_city"] = str(segment.to_city_id)
        values[f"itineraries-{index}-starts_on"] = segment.starts_on.isoformat()
        values[f"itineraries-{index}-ends_on"] = segment.ends_on.isoformat()
        values[f"itineraries-{index}-task"] = segment.task
    for index, row in enumerate(existing):
        values[f"travelers-{index}-id"] = str(row["traveler"].pk)
        if row.get("delete"):
            values[f"travelers-{index}-DELETE"] = "on"
        values[f"travelers-{index}-user"] = str(row["traveler"].user_id)
        values[f"travelers-{index}-assignment"] = row.get("assignment", "现场工作")
    for offset, user in enumerate(new_users, start=len(existing)):
        values[f"travelers-{offset}-user"] = str(user.pk)
        values[f"travelers-{offset}-assignment"] = "支援"
    return values


def test_start_change_requires_initiator(factory):
    data = factory()
    with pytest.raises(PermissionDenied):
        start_change(data.req, data.outsider)


def test_start_change_rejects_unsubmitted_request(factory):
    draft = factory(approved=False)
    with pytest.raises(BusinessRuleError):
        start_change(draft.req, draft.initiator)


def test_change_without_budget_increase_restores_previous_status(factory, client):
    data = factory()
    add_itinerary(data.req)
    people = current_people(data.req)

    start_change(data.req, data.initiator, "调整人员")
    data.req.refresh_from_db()
    assert data.req.status == Status.CHANGING
    assert data.req.change_from_status == Status.REPORTING
    assert data.req.change_base_estimate == Decimal("480.00")

    client.force_login(data.initiator)
    response = client.post(
        reverse("travel:change-edit", args=[data.req.pk]),
        change_payload(
            data.req,
            existing=[{"traveler": person, "assignment": "现场工作"} for person in people],
        ),
    )
    assert response.status_code == 302
    data.req.refresh_from_db()
    assert data.req.status == Status.REPORTING
    assert data.req.revision == 2
    assert ProcessLog.objects.filter(request=data.req, kind="core.change.skip").count() == 1


def test_change_with_budget_increase_restarts_approval(factory, client):
    data = factory(mode=WorkflowMode.CHECK_ONLY, overlap=False)
    add_itinerary(data.req)
    TravelStandard.objects.update_or_create(
        level="C",
        city_category="MAJOR",
        defaults={"daily_rate": "100.00", "long_stay_rate": "100.00"},
    )
    City.objects.update_or_create(name="北京", defaults={"is_major": True})
    third = User.objects.create(
        username="TEST-THIRD",
        display_name="TEST-THIRD",
        department=data.dept,
        eligible_traveler=True,
    )

    start_change(data.req, data.initiator, "增加人员")
    people = current_people(data.req)
    client.force_login(data.initiator)
    response = client.post(
        reverse("travel:change-edit", args=[data.req.pk]),
        change_payload(
            data.req,
            existing=[{"traveler": person, "assignment": "现场工作"} for person in people],
            new_users=[third],
        ),
    )
    assert response.status_code == 302

    data.req.refresh_from_db()
    assert data.req.status == Status.PENDING_APPROVAL
    assert data.req.revision == 2
    assert data.req.travelers.filter(removed_at__isnull=True).count() == 3
    assert CheckTask.objects.filter(request=data.req, status=CheckTaskStatus.PENDING).exists()
    assert ProcessLog.objects.filter(request=data.req, kind="core.change.restart").exists()


def test_change_removes_people_softly_and_reuses_row_when_readded(factory, client):
    data = factory()
    add_itinerary(data.req)
    victim, keeper = current_people(data.req)
    victim_report = data.req.reports.get(traveler=victim)

    start_change(data.req, data.initiator, "减少人员")
    client.force_login(data.initiator)
    response = client.post(
        reverse("travel:change-edit", args=[data.req.pk]),
        change_payload(
            data.req,
            existing=[
                {"traveler": victim, "delete": True},
                {"traveler": keeper, "assignment": "负责人"},
            ],
        ),
    )
    assert response.status_code == 302

    data.req.refresh_from_db()
    victim.refresh_from_db()
    victim_report.refresh_from_db()
    assert data.req.status == Status.REPORTING
    assert victim.removed_at is not None
    assert data.req.travelers.filter(removed_at__isnull=True).count() == 1
    assert victim_report.status == ReportStatus.VOID

    # 再次变更把同一人加回：复用原人员行，不产生重复记录。
    start_change(data.req, data.initiator, "恢复人员")
    response = client.post(
        reverse("travel:change-edit", args=[data.req.pk]),
        change_payload(
            data.req,
            existing=[{"traveler": keeper, "assignment": "负责人"}],
            new_users=[victim.user],
        ),
    )
    assert response.status_code == 302
    data.req.refresh_from_db()
    victim.refresh_from_db()
    assert data.req.travelers.count() == 2
    assert victim.removed_at is None
    assert data.req.travelers.filter(removed_at__isnull=True).count() == 2


def test_change_freezes_submission_and_cancel(factory):
    data = factory()
    add_itinerary(data.req)
    start_change(data.req, data.initiator, "冻结")

    with pytest.raises(AlreadyHandled):
        submit(data.req, data.initiator)
    with pytest.raises(BusinessRuleError):
        cancel(data.req, data.initiator, "尝试取消")
    report = data.req.reports.first()
    with pytest.raises(BusinessRuleError):
        submit_report(report, report.traveler.user, CONTENT)


def test_change_endpoints_require_initiator_and_post(client, factory):
    data = factory()
    url = reverse("travel:change", args=[data.req.pk])

    client.force_login(data.outsider)
    assert client.get(url).status_code == 405
    assert client.post(url, {"reason": "越权"}).status_code == 302
    data.req.refresh_from_db()
    assert data.req.status == Status.REPORTING
    assert client.get(reverse("travel:change-edit", args=[data.req.pk])).status_code == 403

    client.force_login(data.initiator)
    assert client.post(url, {"reason": "调整人员"}).status_code == 302
    data.req.refresh_from_db()
    assert data.req.status == Status.CHANGING
    page = client.get(reverse("travel:change-edit", args=[data.req.pk]))
    assert page.status_code == 200
    assert "出差任务变更表" in page.content.decode()


def test_change_can_withdraw_whole_request(factory, client):
    data = factory()
    start_change(data.req, data.initiator, "变更中撤回")
    reports = list(data.req.reports.all())
    assert reports

    client.force_login(data.initiator)
    detail = client.get(reverse("travel:detail", args=[data.req.pk]))
    assert "撤回申请" in detail.content.decode()

    assert client.post(reverse("travel:withdraw", args=[data.req.pk])).status_code == 302
    data.req.refresh_from_db()
    assert data.req.status == Status.CANCELLED
    for report in reports:
        report.refresh_from_db()
        assert report.status == ReportStatus.VOID


def test_change_withdraw_requires_initiator(factory):
    data = factory()
    start_change(data.req, data.initiator, "变更中撤回")
    with pytest.raises(PermissionDenied):
        withdraw_request(data.req, data.outsider)


def test_change_can_start_during_cost_approval(factory, client):
    data = factory(mode=WorkflowMode.APPROVAL)
    data.req.refresh_from_db()
    assert data.req.status == Status.PENDING_COST_APPROVAL

    client.force_login(data.initiator)
    body = client.get(reverse("travel:detail", args=[data.req.pk])).content.decode()
    assert "申请变更" in body
    assert "撤回申请" in body

    response = client.post(
        reverse("travel:change", args=[data.req.pk]), {"reason": "费用审核阶段修改"}
    )
    assert response.status_code == 302
    data.req.refresh_from_db()
    assert data.req.status == Status.CHANGING
    assert data.req.change_from_status == Status.PENDING_COST_APPROVAL


def test_change_during_cost_approval_without_increase_returns_to_cost_approval(factory, client):
    data = factory(mode=WorkflowMode.APPROVAL)
    add_itinerary(data.req)
    people = current_people(data.req)
    start_change(data.req, data.initiator, "费用审核阶段修改")

    client.force_login(data.initiator)
    response = client.post(
        reverse("travel:change-edit", args=[data.req.pk]),
        change_payload(
            data.req,
            existing=[{"traveler": person, "assignment": "现场工作"} for person in people],
        ),
    )
    assert response.status_code == 302
    data.req.refresh_from_db()
    assert data.req.status == Status.PENDING_COST_APPROVAL
    assert data.req.revision == 2
    assert ProcessLog.objects.filter(request=data.req, kind="core.change.skip").exists()

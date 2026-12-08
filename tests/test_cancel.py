import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from apps.core.api import (
    BusinessRuleError,
    InvalidTransition,
    Status,
    WorkflowMode,
    approve_cost,
    reject_cost,
    transition,
)
from apps.core.models import Notification, ProcessLog
from apps.reports.api import all_signed, sign, submit_report
from apps.reports.models import Report, ReportStatus
from apps.travel.services import cancel

CONTENT = {"location": "测试地点", "matters": "完成测试任务", "eas_amount": "125.50"}


def test_cancel_from_approved_without_reports(factory):
    data = factory(approved=False)
    transition(data.req, Status.APPROVED, data.initiator)
    data.req.refresh_from_db()
    assert data.req.reports.count() == 0
    before = Notification.objects.count()

    cancel(data.req, data.initiator, "行程临时取消")

    data.req.refresh_from_db()
    assert data.req.status == Status.CANCELLED
    assert Notification.objects.count() > before
    assert ProcessLog.objects.filter(request=data.req, kind="core.request.cancel").count() == 1


def test_cancel_from_reporting_voids_reports_and_keeps_records(factory):
    data = factory()
    first, second = list(data.req.reports.order_by("employee_code"))
    submit_report(first, data.travelers[0], CONTENT)
    sign(first, data.leader, "同意")
    first.refresh_from_db()
    assert first.status == ReportStatus.SIGNED
    decisions = first.decisions.count()

    cancel(data.req, data.initiator, "客户取消本次任务")

    data.req.refresh_from_db()
    assert data.req.status == Status.CANCELLED
    assert set(Report.objects.filter(request=data.req).values_list("status", flat=True)) == {
        ReportStatus.VOID
    }
    first.refresh_from_db()
    assert first.decisions.count() == decisions
    assert first.content["location"] == "测试地点"
    assert not all_signed(data.req)
    assert ProcessLog.objects.filter(request=data.req, kind="reports.void").count() == 1
    assert ProcessLog.objects.filter(request=data.req, kind="core.request.cancel").count() == 1


def test_only_initiator_can_cancel(factory):
    data = factory()
    for actor in (data.leader, data.outsider, data.travelers[0]):
        with pytest.raises(PermissionDenied):
            cancel(data.req, actor, "理由")
    data.req.refresh_from_db()
    assert data.req.status == Status.REPORTING


def test_cancel_requires_reason(factory):
    data = factory()
    with pytest.raises(BusinessRuleError):
        cancel(data.req, data.initiator, "   ")
    data.req.refresh_from_db()
    assert data.req.status == Status.REPORTING


def test_cancel_rejects_other_statuses(factory):
    data = factory(approved=False)
    with pytest.raises(BusinessRuleError):
        cancel(data.req, data.initiator, "理由")


@pytest.mark.parametrize("target", ["REVISION", "PENDING_COST_APPROVAL", "PENDING_APPROVAL"])
def test_cancel_from_unapproved_states(factory, target):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
    if target == "REVISION":
        reject_cost(data.req, data.checker, "资料不完整")
    elif target == "PENDING_APPROVAL":
        approve_cost(data.req, data.checker)
    data.req.refresh_from_db()
    assert data.req.status == target

    cancel(data.req, data.initiator, "临时取消")

    data.req.refresh_from_db()
    assert data.req.status == Status.CANCELLED
    assert not data.req.reports.exists()


def test_cancel_rejects_repeat(factory):
    data = factory()
    cancel(data.req, data.initiator, "第一次取消")
    with pytest.raises(BusinessRuleError):
        cancel(data.req, data.initiator, "重复取消")


def test_cancelled_is_terminal(factory):
    data = factory()
    cancel(data.req, data.initiator, "终止")
    with pytest.raises(InvalidTransition):
        transition(data.req, Status.CLOSED, data.leader)


def test_cancel_view_redirects_and_marks_request(factory, client):
    data = factory()
    client.force_login(data.initiator)
    url = reverse("travel:cancel", args=[data.req.pk])

    assert client.get(url).status_code == 405
    response = client.post(url, {"reason": "行程调整"})

    assert response.status_code == 302
    data.req.refresh_from_db()
    assert data.req.status == Status.CANCELLED


def test_cancel_view_denies_non_initiator(factory, client):
    data = factory()
    client.force_login(data.leader)

    response = client.post(reverse("travel:cancel", args=[data.req.pk]), {"reason": "越权"})

    assert response.status_code == 302
    data.req.refresh_from_db()
    assert data.req.status == Status.REPORTING


def test_report_detail_shows_void_after_cancel(factory, client):
    data = factory()
    report = data.req.reports.first()
    cancel(data.req, data.initiator, "取消后报告作废")
    report.refresh_from_db()
    client.force_login(report.traveler.user)

    response = client.get(reverse("reports:detail", args=[report.pk]))

    assert response.status_code == 200
    assert response.context["can_edit"] is False
    html = response.content.decode()
    assert "报告已作废" in html
    assert 'name="matters"' not in html

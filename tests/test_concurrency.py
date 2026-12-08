from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import close_old_connections

from apps.core.api import AlreadyHandled, Status, TravelRequest, User, WorkflowMode, approve_cost
from apps.core.models import CostApproval, ProcessLog
from apps.reports.api import activate, sign, submit_report
from apps.reports.models import Report


def concurrently(function, arguments):
    barrier = Barrier(len(arguments))

    def worker(argument):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            return function(argument)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=len(arguments)) as executor:
        return list(executor.map(worker, arguments))


@pytest.mark.django_db(transaction=True)
def test_two_cost_checkers_only_one_wins(factory):
    data = factory(mode=WorkflowMode.APPROVAL)

    def approve(user_id):
        try:
            approve_cost(TravelRequest.objects.get(pk=data.req.pk), User.objects.get(pk=user_id))
            return "ok"
        except AlreadyHandled:
            return "handled"

    assert sorted(concurrently(approve, [data.checker.pk, data.checker2.pk])) == ["handled", "ok"]
    assert CostApproval.objects.filter(request=data.req).count() == 1


@pytest.mark.django_db(transaction=True)
def test_two_leaders_same_report_only_one_wins(factory):
    data = factory(count=1)
    activate(data.req)
    report = data.req.reports.get()
    submit_report(
        report,
        data.travelers[0],
        {"location": "测试地点", "matters": "完成任务", "eas_amount": "100.00"},
    )

    def approve(user_id):
        try:
            sign(Report.objects.get(pk=report.pk), User.objects.get(pk=user_id), "同意")
            return "ok"
        except AlreadyHandled:
            return "handled"

    assert sorted(concurrently(approve, [data.leader.pk, data.leader2.pk])) == ["handled", "ok"]
    assert ProcessLog.objects.filter(request=data.req, to_status=Status.CLOSED).count() == 1


@pytest.mark.django_db(transaction=True)
def test_two_last_reports_close_once(factory):
    data = factory()
    activate(data.req)
    reports = list(data.req.reports.order_by("employee_code"))
    for report, traveler in zip(reports, data.travelers, strict=True):
        submit_report(
            report,
            traveler,
            {"location": "测试地点", "matters": "完成任务", "eas_amount": "100.00"},
        )

    def approve(pair):
        report_id, user_id = pair
        sign(Report.objects.get(pk=report_id), User.objects.get(pk=user_id), "同意")
        return "ok"

    assert concurrently(
        approve, [(reports[0].pk, data.leader.pk), (reports[1].pk, data.leader2.pk)]
    ) == ["ok", "ok"]
    data.req.refresh_from_db()
    assert data.req.status == Status.CLOSED
    assert ProcessLog.objects.filter(request=data.req, to_status=Status.CLOSED).count() == 1

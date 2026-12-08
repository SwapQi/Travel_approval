import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.core.api import (
    Relation,
    Section,
    Status,
    relations_of,
    request_context,
    sections_for,
    transition,
)
from apps.reports.api import activate, dispatch, section_context, submit_report
from apps.reports.models import Report


@pytest.mark.parametrize(
    "role", ["initiator", "travelers", "checker", "leader", "outsider", "admin"]
)
def test_sections_matrix(factory, role):
    data = factory()
    user = data.travelers[0] if role == "travelers" else getattr(data, role)
    actual = sections_for(user, data.req)
    if role in {"initiator", "travelers"}:
        assert Section.BUDGET_FULL not in actual
        assert Section.BUDGET_BRIEF not in actual
        assert Section.CHECK_RESULT not in actual
    if role == "travelers":
        assert Relation.TRAVELER in relations_of(user, data.req)
        assert Section.REPORT_OWN in actual
    if role == "checker":
        assert Section.BUDGET_FULL in actual
        assert Section.REPORT_CONTENT not in actual
    if role == "leader":
        assert Section.REPORT_CONTENT in actual
        assert Section.BUDGET_FULL not in actual
    if role == "outsider":
        assert not actual
        assert request_context(data.req, user) == {}
    if role == "admin":
        assert Section.BUDGET_FULL in actual


def test_unauthorized_sections_do_not_query_reports(factory):
    data = factory()
    with CaptureQueriesContext(connection) as queries:
        result = section_context(data.req, data.outsider)
    assert result == {}
    assert not any('FROM "reports_report"' in query["sql"] for query in queries)


def test_traveler_only_sees_own_report(client, factory):
    data = factory()
    activate(data.req)
    report = Report.objects.get(traveler__user=data.travelers[0])
    submit_report(
        report,
        data.travelers[0],
        {"location": "测试地点", "matters": "本人报告专属内容", "eas_amount": "100.00"},
    )
    client.force_login(data.travelers[0])
    response = client.get(reverse("reports:detail", args=[report.pk]))
    assert response.status_code == 200
    assert "本人报告专属内容" in response.content.decode()
    for forbidden in ["budget", "balance", "estimate", "threshold", "预估", "余额", "扣减", "阈值"]:
        assert forbidden not in response.content.decode()
        assert forbidden not in str(response.context["report"])
    listing = client.get(reverse("reports:mine"))
    assert listing.status_code == 200
    assert listing.context["pagination"]["pages"] == 1
    assert isinstance(listing.context["reports"][0], dict)
    other = Report.objects.get(traveler__user=data.travelers[1])
    assert client.get(reverse("reports:detail", args=[other.pk])).status_code == 403


@pytest.mark.parametrize("target", ["PENDING_APPROVAL", "REPORTING", "CHANGING", "CANCELLED"])
def test_traveler_detail_hides_budget_wording(client, factory, target):
    """出差人员查看单据详情时，任何状态都不得出现预算相关措辞。"""
    data = factory(overlap=False)
    if target != "PENDING_APPROVAL":
        transition(data.req, Status.APPROVED, data.leader)
    if target == "REPORTING":
        dispatch(data.req)
    elif target == "CHANGING":
        transition(data.req, Status.CHANGING, data.initiator, "调整行程")
    elif target == "CANCELLED":
        transition(data.req, Status.CANCELLED, data.initiator, "行程取消")
    client.force_login(data.travelers[0])
    response = client.get(reverse("travel:detail", args=[data.req.pk]))
    assert response.status_code == 200
    html = response.content.decode()
    for forbidden in ["预估", "预算", "金额", "余额", "阈值"]:
        assert forbidden not in html


def test_no_content_query_for_unauthorized_detail(client, factory):
    data = factory()
    report = data.req.reports.first()
    client.force_login(data.outsider)
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse("reports:detail", args=[report.pk]))
    assert response.status_code == 403
    assert not any('"reports_report"."content"' in query["sql"] for query in queries)


def test_activation_permission_and_post_only(client, factory):
    data = factory()
    url = reverse("reports:activate", args=[data.req.pk])
    client.force_login(data.outsider)
    assert client.post(url).status_code == 403
    client.force_login(data.initiator)
    assert client.get(url).status_code == 405
    assert client.post(url).status_code == 302
    data.req.refresh_from_db()
    assert data.req.status == "REPORTING"


def test_workflow_and_accounts_default_deny(client, factory):
    data = factory()
    client.force_login(data.travelers[0])
    assert client.get(reverse("core:workflow")).status_code == 403
    assert client.get(reverse("core:accounts")).status_code == 403
    assert (
        client.post(
            reverse("core:identity-switch"), {"employee_code": data.admin.username}
        ).status_code
        == 403
    )
    client.force_login(data.admin)
    assert client.get(reverse("core:workflow")).status_code == 200


def test_accounts_show_real_users_and_mobile_cards(client, factory):
    data = factory()
    client.force_login(data.admin)
    response = client.get(reverse("core:accounts"))
    html = response.content.decode()
    assert response.status_code == 200
    assert response.context["page"].paginator.count == 9
    assert data.initiator.username in html
    assert data.dept.name in html
    assert 'class="t-admin-account-list"' in html
    assert 'class="t-admin-account-card"' in html
    assert "900,000.00" not in html


def test_workflow_shows_real_version_and_configuration_form(client, factory):
    data = factory()
    client.force_login(data.admin)
    response = client.get(reverse("core:workflow"))
    html = response.content.decode()
    assert response.status_code == 200
    assert response.context["current"] in html
    assert 'class="t-admin-workflow-form" method="post"' in html
    assert 'name="mode"' in html
    assert "在途及驳回重提单据" in html
    assert "900,000.00" not in html


def test_login_csrf_and_logout(client, factory):
    factory()
    response = client.get(reverse("core:login"))
    assert response.status_code == 200
    assert "工号" in response.content.decode()
    assert "csrfmiddlewaretoken" in response.content.decode()
    assert client.get(reverse("core:logout")).status_code == 405

from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from apps.core.api import (
    AlreadyHandled,
    BusinessRuleError,
    Status,
    WorkflowMode,
    reject_cost,
    transition,
)
from apps.core.models import Notification, ProcessLog
from apps.reports.api import (
    activate,
    all_signed,
    department_report_progress,
    dispatch,
    reject_report,
    report_progress,
    sign,
    submit_report,
    void_reports,
    withdraw_report,
)
from apps.reports.forms import ReportForm
from apps.reports.models import Report, ReportStatus

CONTENT = {"location": "测试地点", "matters": "完成测试任务", "eas_amount": "125.50"}


def test_reports_are_editable_immediately_and_dispatch_is_idempotent(factory):
    data = factory()
    before = Notification.objects.count()
    dispatch(data.req)
    assert Notification.objects.count() == before
    assert data.req.reports.count() == len(data.travelers)
    assert set(data.req.reports.values_list("status", flat=True)) == {ReportStatus.EDITING}
    activate(data.req)
    before = Notification.objects.count()
    activate(data.req)
    assert Notification.objects.count() == before
    assert data.req.status == Status.REPORTING
    assert set(data.req.reports.values_list("status", flat=True)) == {ReportStatus.EDITING}


def test_and_join_and_single_rejection(factory):
    data = factory()
    activate(data.req)
    first, second = list(data.req.reports.order_by("employee_code"))
    submit_report(first, data.travelers[0], CONTENT)
    submit_report(second, data.travelers[1], CONTENT)
    sign(first, data.leader, "第一份同意")
    data.req.refresh_from_db()
    assert data.req.status == Status.REPORTING
    reject_report(second, data.leader2, "请补充内容")
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.status == ReportStatus.SIGNED
    assert second.status == ReportStatus.REVISION
    assert not all_signed(data.req)
    submit_report(second, data.travelers[1], CONTENT)
    sign(second, data.leader2, "第二份同意")
    data.req.refresh_from_db()
    assert data.req.status == Status.CLOSED
    assert data.req.closed_at
    assert all_signed(data.req)
    assert second.decisions.count() == 2
    with pytest.raises(AlreadyHandled):
        sign(second, data.leader, "重复同意")
    assert ProcessLog.objects.filter(request=data.req, to_status=Status.CLOSED).count() == 1


def test_ownership_activation_and_whitelist(factory):
    data = factory()
    report = data.req.reports.first()
    assert data.req.status == Status.REPORTING
    with pytest.raises(BusinessRuleError):
        submit_report(report, report.traveler.user, {**CONTENT, "eas_amount": "-1"})
    activate(data.req)
    with pytest.raises(PermissionDenied):
        submit_report(report, data.outsider, CONTENT)
    submit_report(
        report,
        report.traveler.user,
        {**CONTENT, "budget_balance": "不得保存", "effect_assessment": "不得保存"},
    )
    assert report.content == {
        "location": "测试地点",
        "matters": "完成测试任务",
        "eas_reimbursement_no": "",
        "source_unit": "",
    }
    assert report.eas_amount == Decimal("125.50")
    with pytest.raises(PermissionDenied):
        sign(report, data.outsider, "同意")
    with pytest.raises(BusinessRuleError):
        reject_report(report, data.leader, "")


def test_cannot_close_with_missing_or_unsigned_report(factory):
    data = factory()
    activate(data.req)
    with pytest.raises(BusinessRuleError):
        transition(data.req, Status.CLOSED, data.leader)
    Report.objects.filter(request=data.req).first().delete()
    assert not all_signed(data.req)


def test_changed_personnel_syncs_reports_incrementally(factory):
    data = factory()
    from django.utils import timezone

    from apps.core.api import Traveler, User

    removed = data.req.travelers.order_by("employee_code").first()
    removed_report = data.req.reports.get(traveler=removed)

    # 模拟变更：移除一名人员并新增一名人员。
    Traveler.objects.filter(pk=removed.pk).update(removed_at=timezone.now())
    newcomer = User.objects.create(
        username="TEST-NEWCOMER",
        display_name="TEST-NEWCOMER",
        department=data.dept,
        eligible_traveler=True,
    )
    Traveler.objects.bulk_create(
        [
            Traveler(
                request=data.req,
                user=newcomer,
                employee_code=newcomer.username,
                name=newcomer.display_name,
            )
        ]
    )

    dispatch(data.req)

    removed_report.refresh_from_db()
    assert removed_report.status == ReportStatus.VOID
    assert data.req.reports.filter(employee_code="TEST-NEWCOMER").exists()
    assert not all_signed(data.req)


def test_self_approval_denied(factory):
    data = factory()
    activate(data.req)
    report = data.req.reports.first()
    traveler = report.traveler.user
    data.cost.leaders.add(traveler)
    submit_report(report, traveler, CONTENT)
    with pytest.raises(BusinessRuleError):
        sign(report, traveler, "本人同意")


def test_report_withdraw_before_sign_and_retain_eas_amount(factory, client):
    data = factory()
    report = data.req.reports.first()
    traveler = report.traveler.user
    submit_report(report, traveler, CONTENT)
    with pytest.raises(PermissionDenied):
        withdraw_report(report, data.outsider)
    client.force_login(traveler)
    url = reverse("reports:withdraw", args=[report.pk])
    assert client.get(url).status_code == 405
    assert client.post(url).status_code == 302
    report.refresh_from_db()
    assert report.status == ReportStatus.EDITING
    assert report.eas_amount == Decimal("125.50")
    submit_report(report, traveler, {**CONTENT, "eas_amount": "98.00"})
    assert report.revision == 2
    sign(report, data.leader, "同意")
    with pytest.raises(AlreadyHandled):
        withdraw_report(report, traveler)
    assert report.eas_amount == Decimal("98.00")
    assert ProcessLog.objects.filter(request=data.req, kind="reports.withdraw").count() == 1


def test_report_detail_renders_real_fields_and_task_context(factory, client):
    data = factory()
    report = data.req.reports.first()
    client.force_login(report.traveler.user)

    response = client.get(reverse("reports:detail", args=[report.pk]))

    assert response.status_code == 200
    assert response.context["can_edit"] is True
    html = response.content.decode()
    for field in (
        "location",
        "eas_reimbursement_no",
        "source_unit",
        "matters",
        "eas_amount",
    ):
        assert f'name="{field}"' in html
    assert 'name="eas_application_no"' not in html
    for label in ("关联任务与基本信息", "出差工作汇报", "申请出发日期", "申请返回日期"):
        assert label in html
    assert "保存草稿" in html
    assert "提交报告" in html
    assert "实际出差时间" not in html
    assert "补充附件" not in html


def test_report_view_saves_validated_draft_without_submitting(factory, client):
    data = factory()
    report = data.req.reports.first()
    client.force_login(report.traveler.user)
    before = Notification.objects.count()

    response = client.post(
        reverse("reports:detail", args=[report.pk]),
        {
            **CONTENT,
            "eas_reimbursement_no": "TEST-EAS-REIMBURSEMENT",
            "source_unit": "测试来源单位",
            "effect_assessment": "不得由本人填写",
            "budget_balance": "不得保存",
            "action": "save",
        },
    )

    assert response.status_code == 302
    report.refresh_from_db()
    assert report.status == ReportStatus.EDITING
    assert report.revision == 0
    assert report.submitted_at is None
    assert report.eas_amount == Decimal("125.50")
    assert report.content == {
        "location": "测试地点",
        "matters": "完成测试任务",
        "eas_reimbursement_no": "TEST-EAS-REIMBURSEMENT",
        "source_unit": "测试来源单位",
    }
    assert Notification.objects.count() == before
    client.force_login(data.leader)
    signing = client.get(reverse("reports:pending"))
    assert signing.status_code == 200
    assert signing.context["reports"] == []


def test_report_view_submits_and_denies_further_edit(factory, client):
    data = factory()
    report = data.req.reports.first()
    traveler = report.traveler.user
    client.force_login(traveler)
    before = Notification.objects.count()
    url = reverse("reports:detail", args=[report.pk])

    response = client.post(url, {**CONTENT, "action": "submit"})

    assert response.status_code == 302
    report.refresh_from_db()
    assert report.status == ReportStatus.SUBMITTED
    assert report.revision == 1
    assert report.submitted_at is not None
    assert Notification.objects.count() > before
    detail = client.get(url)
    assert detail.context["can_edit"] is False
    assert 'name="matters"' not in detail.content.decode()
    assert (
        client.post(url, {**CONTENT, "location": "绕过修改", "action": "save"}).status_code == 403
    )
    report.refresh_from_db()
    assert report.content["location"] == "测试地点"
    assert report.revision == 1


def test_report_view_rejects_non_owner_post(factory, client):
    data = factory()
    report = data.req.reports.get(traveler__user=data.travelers[0])
    client.force_login(data.travelers[1])

    response = client.post(
        reverse("reports:detail", args=[report.pk]), {**CONTENT, "action": "submit"}
    )

    assert response.status_code == 403
    report.refresh_from_db()
    assert report.status == ReportStatus.EDITING
    assert report.content == {}
    assert report.eas_amount is None


def test_report_view_invalid_draft_shows_server_errors(factory, client):
    data = factory()
    report = data.req.reports.first()
    client.force_login(report.traveler.user)

    response = client.post(
        reverse("reports:detail", args=[report.pk]),
        {"location": "测试地点", "matters": "", "eas_amount": "-1", "action": "save"},
    )

    assert response.status_code == 200
    assert "matters" in response.context["report_form"].errors
    assert "eas_amount" in response.context["report_form"].errors
    assert "errorlist" in response.content.decode()
    report.refresh_from_db()
    assert report.status == ReportStatus.EDITING
    assert report.content == {}
    assert report.eas_amount is None


def test_actual_amount_must_be_positive_with_two_decimals():
    base = {"location": "测试地点", "matters": "完成测试任务"}
    assert "eas_amount" in ReportForm({**base, "eas_amount": "0"}).errors
    assert "eas_amount" in ReportForm({**base, "eas_amount": "-1"}).errors
    assert "eas_amount" in ReportForm({**base, "eas_amount": "125.555"}).errors
    assert "eas_amount" in ReportForm({**base, "eas_amount": ""}).errors
    assert ReportForm({**base, "eas_amount": "0.01"}).is_valid()
    assert ReportForm({**base, "eas_amount": "125.55"}).is_valid()


def test_report_events_track_full_lifecycle(factory, client):
    data = factory()
    report = data.req.reports.first()
    traveler = report.traveler.user

    def kinds(target):
        return list(target.events.values_list("kind", flat=True))

    # 生成节点：差前审批通过后系统自动派发，无人工操作人。
    assert kinds(report) == ["dispatched"]
    created_event = report.events.get()
    assert created_event.actor_id is None
    assert "系统自动生成" in created_event.remark

    submit_report(report, traveler, CONTENT)
    report.refresh_from_db()
    assert kinds(report) == ["dispatched", "submitted"]
    assert report.events.get(kind="submitted").actor_id == traveler.pk

    withdraw_report(report, traveler)
    report.refresh_from_db()
    assert kinds(report)[-1] == "withdrawn"

    submit_report(report, traveler, CONTENT, submit=False)
    report.refresh_from_db()
    assert kinds(report)[-1] == "draft_saved"

    submit_report(report, traveler, CONTENT)
    reject_report(report, data.leader, "请补充实际金额说明")
    report.refresh_from_db()
    rejected = report.events.get(kind="rejected")
    assert rejected.actor_id == data.leader.pk
    assert rejected.remark == "请补充实际金额说明"

    submit_report(report, traveler, CONTENT)
    sign(report, data.leader, "同意签署")
    report.refresh_from_db()
    signed = report.events.get(kind="signed")
    assert signed.actor_id == data.leader.pk
    assert signed.remark == "同意签署"
    assert kinds(report) == [
        "dispatched",
        "submitted",
        "withdrawn",
        "draft_saved",
        "submitted",
        "rejected",
        "submitted",
        "signed",
    ]

    # 详情页渲染流程节点时间线，系统节点标注"系统"。
    client.force_login(traveler)
    html = client.get(reverse("reports:detail", args=[report.pk])).content.decode()
    assert "流程节点" in html
    assert "报告生成" in html
    assert "操作人：系统" in html

    # 取消出差：全部报告作废并记录作废节点。
    other = data.req.reports.exclude(pk=report.pk).first()
    void_reports(data.req, data.leader, "出差取消")
    report.refresh_from_db()
    assert report.status == ReportStatus.VOID
    assert "出差取消" in report.events.get(kind="voided").remark
    assert other.events.filter(kind="voided").exists()


def test_report_progress_counts_dispatch_rows_as_denominator(factory):
    """填报进度分母为二级审批后派发的报告行数，全量累计而非按月。"""
    data = factory()
    progress = report_progress()
    assert progress == {"total": 2, "signed": 0, "submitted": 0, "pending": 2, "rate": 0}

    first = data.req.reports.get(traveler__user=data.travelers[0])
    submit_report(first, data.travelers[0], CONTENT)
    sign(first, data.leader, "同意")

    assert report_progress() == {
        "total": 2,
        "signed": 1,
        "submitted": 0,
        "pending": 1,
        "rate": 50,
    }
    # 个人进度只看本人作为出差人员的报告。
    mine = report_progress(user=data.travelers[0])
    assert (mine["total"], mine["signed"], mine["rate"]) == (1, 1, 100)
    other = report_progress(user=data.travelers[1])
    assert (other["total"], other["signed"], other["rate"]) == (1, 0, 0)


def test_report_progress_excludes_void_reports(factory):
    """整单作废后全部报告置 VOID，不计入分母。"""
    data = factory()
    void_reports(data.req, data.leader, "出差取消")
    assert report_progress()["total"] == 0


def test_report_progress_excludes_rejected_requests(factory):
    """二级审批被驳回的单据不派发报告，不进分母。"""
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
    reject_cost(data.req, data.checker, "预算超支")
    assert data.req.reports.count() == 0
    assert report_progress() == {"total": 0, "signed": 0, "submitted": 0, "pending": 0, "rate": 0}


def test_department_report_progress_groups_by_traveler_department(factory):
    data = factory()
    rows = department_report_progress()
    assert rows == [{"department_id": data.dept.pk, "total": 2, "signed": 0}]

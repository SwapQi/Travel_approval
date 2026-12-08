from unittest.mock import patch

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from apps.core.api import (
    BusinessRuleError,
    InvalidTransition,
    Status,
    TravelType,
    WorkflowMode,
    approve_cost,
    comment_cost,
    reject_cost,
    transition,
    withdraw_request,
)
from apps.core.models import CostApproval, ProcessLog
from apps.travel.forms import RequestForm
from apps.travel.models import ApprovalLog
from apps.travel.selectors import check_tasks_for
from apps.travel.services import approve as approve_dispatch
from apps.travel.services import submit


def test_cost_rejection_requires_reason_and_new_submission(factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
    with pytest.raises(BusinessRuleError):
        reject_cost(data.req, data.checker, "   ")
    with pytest.raises(PermissionDenied):
        reject_cost(data.req, data.outsider, "不符合要求")
    with pytest.raises(BusinessRuleError):
        transition(data.req, Status.REVISION, data.checker, "绕过审核决定")

    reject_cost(data.req, data.checker, "请补充任务说明")
    assert data.req.status == Status.REVISION
    decision = CostApproval.objects.get(request=data.req, revision=1)
    assert decision.approved is False
    assert decision.comment == "请补充任务说明"
    assert ProcessLog.objects.filter(request=data.req, to_status=Status.REVISION).exists()

    transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
    assert data.req.revision == 2
    with pytest.raises(BusinessRuleError):
        transition(data.req, Status.PENDING_APPROVAL, data.checker)
    approve_cost(data.req, data.checker2, "同意")
    assert data.req.status == Status.PENDING_APPROVAL
    assert CostApproval.objects.filter(request=data.req).count() == 2


def test_checker_can_comment_without_approving(factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
    with pytest.raises(PermissionDenied):
        comment_cost(data.req, data.outsider, "无权留言")
    with pytest.raises(BusinessRuleError):
        comment_cost(data.req, data.checker, "  ")
    comment_cost(data.req, data.checker, "请核对差旅任务")
    data.req.refresh_from_db()
    assert data.req.status == Status.PENDING_COST_APPROVAL
    assert CostApproval.objects.filter(request=data.req).count() == 0
    assert ProcessLog.objects.filter(
        request=data.req, kind="core.cost.comment", reason="请核对差旅任务"
    ).exists()


def test_withdraw_pending_application_but_not_approved(factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
    with pytest.raises(PermissionDenied):
        withdraw_request(data.req, data.outsider)
    withdraw_request(data.req, data.initiator)
    assert data.req.status == Status.CANCELLED
    assert ProcessLog.objects.filter(request=data.req, kind="core.request.cancel").count() == 1
    with pytest.raises(InvalidTransition):
        withdraw_request(data.req, data.initiator)


def test_withdraw_after_approval_is_rejected(factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
    approve_cost(data.req, data.checker)
    assert data.req.status == Status.REPORTING
    with pytest.raises(InvalidTransition):
        withdraw_request(data.req, data.initiator)


def test_only_valid_checkers_and_final_approval_trigger_budget(factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    with patch("apps.budget.api.reserve") as reserve:
        transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
        reserve.assert_not_called()
        reject_cost(data.req, data.checker, "资料不完整")
        reserve.assert_not_called()
        transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
        approve_cost(data.req, data.checker)
        reserve.assert_not_called()
        transition(data.req, Status.APPROVED, data.leader)
        reserve.assert_called_once()


def test_empty_checker_configuration_blocks_submission(factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    data.kind.checkers.clear()
    with pytest.raises(BusinessRuleError, match="有效费用审核员"):
        transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
    data.req.refresh_from_db()
    assert data.req.status == Status.DRAFT
    assert data.req.request_no is None


def test_old_checker_cannot_see_resubmitted_request_after_type_change(factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    submit(data.req, data.initiator)
    reject_cost(data.req, data.checker, "请修改出差类型")
    new_type = TravelType.objects.create(
        code="RND_TECH", name="研发部门类", cost_department=data.cost
    )
    new_type.checkers.add(data.checker2)
    data.req.travel_type = new_type
    data.req.save()
    submit(data.req, data.initiator)
    assert not check_tasks_for(data.checker).exists()
    assert check_tasks_for(data.checker2).exists()


def test_word_form_requires_fields_and_excludes_department_opinions(factory):
    data = factory(approved=False)
    form = RequestForm(instance=data.req)
    assert "coordinating_opinion" not in form.fields
    assert "traveler_department_opinion" not in form.fields
    assert "plan" not in form.fields
    for field in ("contact_phone", "project_name", "project_no", "task_source", "objectives"):
        assert form.fields[field].required
    assert list(form.fields["travel_type"].queryset.values_list("code", flat=True)) == [
        "MAINT_SERVICE"
    ]


def test_rejection_and_withdraw_endpoints_are_post_only(factory, client):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
    url = reverse("travel:cost-reject", args=[data.req.pk])
    client.force_login(data.checker)
    assert client.get(url).status_code == 405
    assert client.post(url, {"reason": "  "}).status_code == 302
    data.req.refresh_from_db()
    assert data.req.status == Status.PENDING_COST_APPROVAL
    assert client.post(url, {"reason": "需要修改"}).status_code == 302
    data.req.refresh_from_db()
    assert data.req.status == Status.REVISION
    client.force_login(data.initiator)
    transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
    url = reverse("travel:withdraw", args=[data.req.pk])
    assert client.get(url).status_code == 405
    assert client.post(url).status_code == 302
    data.req.refresh_from_db()
    assert data.req.status == Status.CANCELLED


def test_rejection_and_withdraw_deny_unrelated_users(factory, client):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
    client.force_login(data.outsider)
    assert (
        client.post(
            reverse("travel:cost-reject", args=[data.req.pk]), {"reason": "无权驳回"}
        ).status_code
        == 403
    )
    assert client.post(reverse("travel:withdraw", args=[data.req.pk])).status_code == 403
    data.req.refresh_from_db()
    assert data.req.status == Status.PENDING_COST_APPROVAL


def test_checker_detail_shows_decision_without_fake_budget(factory, client):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
    approve_cost(data.req, data.checker, "核对无误")
    client.force_login(data.checker)
    response = client.get(reverse("travel:detail", args=[data.req.pk]))
    assert response.status_code == 200
    assert "核对无误" in response.content.decode()
    assert "费用基本情况" in response.content.decode()
    assert "9999999" not in response.content.decode()


def test_admin_home_after_login_renders(factory, client):
    data = factory()
    client.force_login(data.admin)
    response = client.get(reverse("core:home"))
    assert response.status_code == 200


def test_dispatch_station_shows_pending_leader_tasks(factory, client):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    transition(data.req, Status.PENDING_COST_APPROVAL, data.initiator)
    approve_cost(data.req, data.checker)

    client.force_login(data.leader)
    home = client.get(reverse("core:home"))
    assert home.status_code == 200
    assert "审批台（派差审批）" in home.content.decode()
    assert reverse("travel:approve-list") in home.content.decode()
    task_list = client.get(reverse("travel:approve-list"))
    assert task_list.status_code == 200
    assert "t-travel-task-list" in task_list.content.decode()
    assert data.req.request_no in task_list.content.decode()

    client.force_login(data.outsider)
    assert "审批台（派差审批）" not in client.get(reverse("core:home")).content.decode()
    transition(data.req, Status.APPROVED, data.leader)
    client.force_login(data.leader)
    # 入口常驻，审批完成后仍可进入审批台，但列表不再包含该单据。
    assert "审批台（派差审批）" in client.get(reverse("core:home")).content.decode()
    assert data.req.request_no not in client.get(reverse("travel:approve-list")).content.decode()


def test_approval_station_cards_show_summary_and_modal_actions(factory, client):
    """两个审批台列表直接展示六项概览，并提供弹窗审批/驳回与来源回跳。"""
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    data.req.project_name = "冷却塔巡检"
    data.req.project_no = "PRJ-2026-001"
    data.req.save()
    submit(data.req, data.initiator)

    client.force_login(data.checker)
    page = client.get(reverse("travel:check"))
    html = page.content.decode()
    assert page.status_code == 200
    for label in ["牵头人", "出差项目名称", "项目号", "出差城市", "出差时间范围"]:
        assert label in html
    assert "出差人员" not in html
    assert "冷却塔巡检" in html and "PRJ-2026-001" in html
    assert data.initiator.display_name in html
    assert reverse("travel:cost-approve", args=[data.req.pk]) in html
    assert reverse("travel:cost-reject", args=[data.req.pk]) in html
    assert 'data-bs-target="#stationApproveModal"' in html
    assert 'name="next"' in html

    response = client.post(
        reverse("travel:cost-approve", args=[data.req.pk]),
        {"comment": "同意", "next": reverse("travel:check")},
    )
    assert response.status_code == 302
    assert response["Location"] == reverse("travel:check")

    client.force_login(data.leader)
    page = client.get(reverse("travel:approve-list"))
    html = page.content.decode()
    assert page.status_code == 200
    assert reverse("travel:approve-action", args=[data.req.pk]) in html
    assert reverse("travel:reject", args=[data.req.pk]) in html
    assert 'data-bs-target="#stationRejectModal"' in html
    response = client.post(
        reverse("travel:approve-action", args=[data.req.pk]),
        {"comment": "同意", "next": reverse("travel:approve-list")},
    )
    assert response.status_code == 302
    assert response["Location"] == reverse("travel:approve-list")


def test_approval_station_history_tab_lists_own_decisions(factory, client):
    """两个审批台的「审批记录」只展示当前账号已作出的决定。"""
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    submit(data.req, data.initiator)

    client.force_login(data.checker)
    approve_cost(data.req, data.checker)
    history = client.get(reverse("travel:check"), {"tab": "history"})
    html = history.content.decode()
    assert history.status_code == 200
    assert "审批记录" in html
    assert data.req.request_no in html
    assert "t-approval-result is-pass" in html
    pending = client.get(reverse("travel:check"), {"tab": "pending"}).content.decode()
    assert "t-approval-result" not in pending

    client.force_login(data.leader)
    response = client.post(
        reverse("travel:approve-action", args=[data.req.pk]),
        {"comment": "同意", "next": reverse("travel:approve-list")},
    )
    assert response.status_code == 302
    history = client.get(reverse("travel:approve-list"), {"tab": "history"})
    html = history.content.decode()
    assert history.status_code == 200
    assert data.req.request_no in html
    assert "t-approval-result is-pass" in html
    assert "审批意见：同意" in html


def test_check_tasks_exclude_requests_past_actionable_states(factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    submit(data.req, data.initiator)
    assert check_tasks_for(data.checker).exists()
    approve_cost(data.req, data.checker)
    assert data.req.status == Status.PENDING_APPROVAL
    assert check_tasks_for(data.checker).exists()

    transition(data.req, Status.APPROVED, data.leader)
    assert not check_tasks_for(data.checker).exists()


def test_detail_limits_cost_dispatch_and_check_actions_to_current_actor(factory, client):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    submit(data.req, data.initiator)
    url = reverse("travel:detail", args=[data.req.pk])

    client.force_login(data.checker)
    page = client.get(url)
    assert page.status_code == 200
    assert "费用审核同意" in page.content.decode()
    # 费用审批模式下查验不会推进流程，不再展示「确认无误」避免误操作。
    assert "确认无误" not in page.content.decode()
    assert "派差审批通过" not in page.content.decode()

    approve_cost(data.req, data.checker)
    client.force_login(data.leader)
    page = client.get(url)
    assert page.status_code == 200
    assert "派差审批通过" in page.content.decode()
    assert "费用审核同意" not in page.content.decode()
    assert "确认无误" not in page.content.decode()


def test_checker_completes_check_without_changing_request_status(factory, client):
    # 只读查验模式：查验仅在审批台留痕，不改变单据状态。
    data = factory(mode=WorkflowMode.CHECK_ONLY, approved=False, overlap=False)
    submit(data.req, data.initiator)
    task = data.req.check_tasks.get(checker=data.checker)
    client.force_login(data.checker)

    page = client.get(reverse("travel:detail", args=[data.req.pk]))
    assert reverse("travel:check-done", args=[task.pk]) in page.content.decode()
    response = client.post(
        reverse("travel:check-done", args=[task.pk]),
        {"action": "confirm", "note": "已核对行程"},
    )
    assert response.status_code == 302
    task.refresh_from_db()
    data.req.refresh_from_db()
    assert task.status == "DONE"
    assert task.note == "已核对行程"
    assert data.req.status == Status.PENDING_APPROVAL


def test_done_check_task_keeps_request_in_cost_approval_queue(factory):
    # 兼容历史误点：查验已完成但费用审批决定未做时，单据仍应留在审核员待办。
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    submit(data.req, data.initiator)
    task = data.req.check_tasks.get(checker=data.checker)
    task.status = "DONE"
    task.save(update_fields=["status"])
    assert check_tasks_for(data.checker).filter(pk=task.pk).exists()


def test_check_done_is_rejected_in_cost_approval_mode(factory, client):
    # 费用审批模式：查验不能替代「费用审核同意」，否则单据会停在待费用审批。
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    submit(data.req, data.initiator)
    task = data.req.check_tasks.get(checker=data.checker)
    client.force_login(data.checker)

    page = client.get(reverse("travel:detail", args=[data.req.pk]))
    assert reverse("travel:check-done", args=[task.pk]) not in page.content.decode()
    response = client.post(reverse("travel:check-done", args=[task.pk]), {"action": "confirm"})
    assert response.status_code == 302

    task.refresh_from_db()
    data.req.refresh_from_db()
    assert task.status == "PENDING"
    assert data.req.status == Status.PENDING_COST_APPROVAL


def test_check_only_withdraw_from_pending_approval(factory):
    # 只读查验模式：查验不拦截，牵头人仍可在派差前撤回整单。
    data = factory(mode=WorkflowMode.CHECK_ONLY, approved=False, overlap=False)
    submit(data.req, data.initiator)
    data.req.refresh_from_db()
    assert data.req.status == Status.PENDING_APPROVAL
    withdraw_request(data.req, data.initiator)
    assert data.req.status == Status.CANCELLED
    assert ProcessLog.objects.filter(request=data.req, kind="core.request.cancel").count() == 1


def test_dispatch_approval_writes_record_after_transition(factory):
    # 派差审批通过：状态流转后写审批记录，部门领导「审批记录」页签有据可查。
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    submit(data.req, data.initiator)
    approve_cost(data.req, data.checker)
    assert data.req.status == Status.PENDING_APPROVAL

    approve_dispatch(data.req, data.leader, "同意派差")
    data.req.refresh_from_db()
    # 派差通过后自动派发报告，状态直接进入 REPORTING。
    assert data.req.status == Status.REPORTING
    log = ApprovalLog.objects.get(request=data.req)
    assert log.actor_id == data.leader.pk
    assert log.approved is True
    assert log.comment == "同意派差"


def test_failed_dispatch_approval_leaves_no_record(factory):
    # 越权审批被拒绝时不留下审批记录，避免「有记录无流转」。
    data = factory(mode=WorkflowMode.APPROVAL, approved=False, overlap=False)
    submit(data.req, data.initiator)
    approve_cost(data.req, data.checker)
    assert data.req.status == Status.PENDING_APPROVAL

    with pytest.raises(PermissionDenied):
        approve_dispatch(data.req, data.outsider, "越权审批")
    data.req.refresh_from_db()
    assert data.req.status == Status.PENDING_APPROVAL
    assert not ApprovalLog.objects.filter(request=data.req).exists()

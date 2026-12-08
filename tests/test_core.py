from datetime import date

import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from apps.core.api import (
    AlreadyHandled,
    BusinessRuleError,
    Status,
    WorkflowMode,
    approve_cost,
    closed_requests,
    extract_request_no,
    generate_request_no,
    switch_workflow,
    transition,
)
from apps.core.models import AuditLog, CostApproval, ProcessLog


def test_first_submit_freezes_and_reject_keeps_version(factory):
    data = factory(overlap=False)
    version = data.req.workflow_version_id
    switch_workflow(WorkflowMode.APPROVAL, data.admin)
    transition(data.req, Status.REVISION, data.leader, "修改内容")
    transition(data.req, Status.PENDING_APPROVAL, data.initiator)
    assert data.req.workflow_version_id == version
    assert data.req.revision == 2
    assert data.req.request_no
    assert AuditLog.objects.count() == 2


def test_cost_approval_any_one_and_duplicate(factory):
    data = factory(mode=WorkflowMode.APPROVAL)
    assert data.req.status == Status.PENDING_COST_APPROVAL
    with pytest.raises(PermissionDenied):
        approve_cost(data.req, data.outsider)
    approve_cost(data.req, data.checker, "同意")
    assert data.req.status == Status.REPORTING
    assert data.req.reports.count() == len(data.travelers)
    assert CostApproval.objects.count() == 1
    with pytest.raises(AlreadyHandled):
        approve_cost(data.req, data.checker2)
    assert CostApproval.objects.count() == 1


def test_cost_approval_without_overlap(factory):
    data = factory(mode=WorkflowMode.APPROVAL, overlap=False)
    approve_cost(data.req, data.checker)
    assert data.req.status == Status.PENDING_APPROVAL
    assert data.req.reports.count() == 0


def test_no_approval_bypass_and_model_status_protection(factory):
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    with pytest.raises(BusinessRuleError):
        transition(data.req, Status.APPROVED, data.initiator)
    data.req.refresh_from_db()
    assert data.req.status == Status.DRAFT
    assert data.req.request_no is None
    assert data.req.workflow_version_id is None
    data.req.status = Status.CLOSED
    with pytest.raises(ValidationError):
        data.req.save()


def test_invalid_transition_and_permission(factory):
    data = factory()
    with pytest.raises(BusinessRuleError):
        transition(data.req, Status.CLOSED, data.leader)
    with pytest.raises(PermissionDenied):
        transition(data.req, Status.CLOSED, data.outsider)
    with pytest.raises(PermissionDenied):
        switch_workflow(WorkflowMode.APPROVAL, data.leader)
    assert ProcessLog.objects.filter(request=data.req).count() == 2


def test_empty_leaders_never_auto_skip(factory):
    data = factory(overlap=False, approved=False)
    data.cost.leaders.clear()
    with pytest.raises(BusinessRuleError):
        transition(data.req, Status.APPROVED, data.initiator)
    transition(data.req, Status.PENDING_APPROVAL, data.initiator)
    assert data.req.status == Status.PENDING_APPROVAL


def test_number_checksum_and_fullwidth(factory):
    factory()
    number = generate_request_no()
    assert number != generate_request_no()
    fullwidth = "".join(chr(ord(char) + 65248) for char in number)
    assert extract_request_no(f"出差事由：{fullwidth}") == number
    assert extract_request_no(" ".join(number)) == number
    damaged = number[:-1] + str((int(number[-1]) + 1) % 10)
    assert extract_request_no(damaged) is None
    assert extract_request_no("无编号") is None


def test_closed_month_validation(factory):
    factory()
    assert not closed_requests(date(2026, 11, 1)).exists()
    with pytest.raises(ValueError):
        closed_requests(date(2026, 11, 2))


def test_inactive_actor_and_out_of_scope(factory):
    data = factory(approved=False)
    data.initiator.is_active = False
    data.initiator.save()
    with pytest.raises(PermissionDenied):
        transition(data.req, Status.APPROVED, data.initiator)
    data.initiator.is_active = True
    data.cost.in_scope = False
    data.cost.save()
    with pytest.raises(BusinessRuleError):
        transition(data.req, Status.APPROVED, data.initiator)

from apps.core.api import Status, transition
from apps.reports.api import activate, dispatch, sign, submit_report


def test_manual_rejection_revision_approval_reports_close(factory):
    """验证 A 的内核流程；B/C 模块尚未实现，不冒充整系统联调。"""
    data = factory(overlap=False)
    transition(data.req, Status.REVISION, data.leader, "补充任务说明")
    transition(data.req, Status.PENDING_APPROVAL, data.initiator)
    transition(data.req, Status.APPROVED, data.leader, "派差同意")
    dispatch(data.req)
    activate(data.req)
    for report in data.req.reports.select_related("traveler__user"):
        submit_report(
            report,
            report.traveler.user,
            {"location": "测试地点", "matters": "完成任务", "eas_amount": "100.00"},
        )
        sign(report, data.leader, "同意")
    data.req.refresh_from_db()
    assert data.req.status == Status.CLOSED

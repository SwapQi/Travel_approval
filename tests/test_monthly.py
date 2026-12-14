from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from zoneinfo import ZoneInfo

import openpyxl
import pytest
from django.urls import reverse

from apps.core.api import (
    City,
    Department,
    Itinerary,
    Role,
    RoleCode,
    Status,
    Traveler,
    TravelRequest,
    User,
    WorkflowMode,
    reject_cost,
    transition,
)
from apps.monthly.services import finance_stats, rejection_stats, report_completion_stats
from apps.reports.api import dispatch, submit_report
from apps.reports.models import Report

TZ = ZoneInfo("Asia/Shanghai")
MONTH = date(2026, 11, 1)
SUBMITTED_AT = datetime(2026, 11, 10, 9, 0, tzinfo=TZ)


def grant_business_admin(user):
    user.roles.add(Role.objects.get(code=RoleCode.BUSINESS_ADMIN))


def make_request(
    data,
    *,
    initiator,
    kind,
    travelers,
    traffic,
    month=MONTH,
    submitted_at=SUBMITTED_AT,
    status=Status.APPROVED,
    project_no="",
    project_name="",
):
    """造一张已提交单据：submitted_at 在创建时预置，默认推进到已通过。"""
    req = TravelRequest.objects.create(
        initiator=initiator,
        initiator_department=initiator.department,
        contact_name="测试联系人",
        travel_type=kind,
        starts_on=date(month.year, month.month, 15),
        ends_on=date(month.year, month.month, 16),
        traffic_fee=Decimal(traffic),
        project_no=project_no,
        project_name=project_name,
        submitted_at=submitted_at,
    )
    city = City.objects.get_or_create(name="测试城市")[0]
    Itinerary.objects.create(
        request=req,
        starts_on=req.starts_on,
        ends_on=req.ends_on,
        from_city=city,
        to_city=city,
    )
    for person in travelers:
        Traveler.objects.create(
            request=req, user=person, employee_code=person.username, name=person.display_name
        )
    if status:
        transition(req, status, initiator)
    return req


def fill_reports(req, amounts):
    """派发报告后按人员提交，写入用于部门占比与项目统计的 EAS 金额。"""
    dispatch(req)
    for traveler, amount in amounts:
        report = Report.objects.get(request=req, traveler__user=traveler)
        submit_report(
            report,
            traveler,
            {
                "location": "测试城市",
                "matters": "测试报告事项",
                "eas_amount": f"{amount:.2f}",
            },
        )


@pytest.fixture
def finance_data(factory):
    """两张 11 月已通过单据 + 一张草稿 + 一张 12 月单据；测试库无城市标准，预估 = 餐补 × 天数 × 人数 + 交通费 × 人数。"""
    data = factory(mode=WorkflowMode.CHECK_ONLY, overlap=True, count=2, approved=False)
    cross_traveler = User.objects.create(
        username="TEST-TRAVELER-CROSS",
        display_name="跨部门出差人员",
        department=data.cost,
        eligible_traveler=True,
    )
    second_initiator = User.objects.create(
        username="TEST-INITIATOR-2", display_name="测试牵头人二", department=data.cost
    )
    first = make_request(
        data,
        initiator=data.initiator,
        kind=data.kind,
        travelers=[data.travelers[0], cross_traveler],
        traffic="300.00",
        project_no="P-001",
        project_name="测试项目甲",
    )
    second = make_request(
        data,
        initiator=second_initiator,
        kind=data.kind,
        travelers=[data.travelers[0]],
        traffic="500.00",
        project_no="P-002",
        project_name="测试项目乙",
    )
    # 出差占比与 TOP10 项目只统计已填写 EAS 差旅金额的报告。
    fill_reports(
        first, [(data.travelers[0], Decimal("800.00")), (cross_traveler, Decimal("600.00"))]
    )
    fill_reports(second, [(data.travelers[0], Decimal("400.00"))])
    # 草稿（未提交但预置了 submitted_at）与 12 月单据都不应计入 11 月统计。
    make_request(
        data,
        initiator=data.initiator,
        kind=data.kind,
        travelers=[data.travelers[1]],
        traffic="999.00",
        status=None,
    )
    make_request(
        data,
        initiator=data.initiator,
        kind=data.kind,
        travelers=[data.travelers[1]],
        traffic="700.00",
        month=date(2026, 12, 1),
        submitted_at=datetime(2026, 12, 10, 9, 0, tzinfo=TZ),
    )
    return data


def test_monthly_dashboard_default_deny(client, factory):
    data = factory()
    url = reverse("monthly:dashboard")

    response = client.get(url)
    assert response.status_code == 302
    assert reverse("core:login") in response.url

    client.force_login(data.outsider)
    assert client.get(url).status_code == 403

    # 无财务角色的普通牵头人、费用审核员、费用承担部门领导都不可见。
    client.force_login(data.initiator)
    assert client.get(url).status_code == 403
    client.force_login(data.checker)
    assert client.get(url).status_code == 403
    client.force_login(data.leader)
    assert client.get(url).status_code == 403

    # 业务管理员、成本人员、系统管理员与超级管理员可见。
    grant_business_admin(data.outsider)
    client.force_login(data.outsider)
    assert client.get(url).status_code == 200
    client.force_login(data.admin)
    assert client.get(url).status_code == 200


def test_monthly_dashboard_shows_real_empty_state(client, factory):
    data = factory()
    grant_business_admin(data.outsider)
    client.force_login(data.outsider)

    # factory 单据经 transition 后 submitted_at 落在当月，须显式访问无数据月份。
    response = client.get(reverse("monthly:dashboard") + "?month=2026-05")
    html = response.content.decode()
    assert response.status_code == 200
    assert "2026年5月暂无已提交的出差单据" in html
    assert 'class="t-monthly-empty"' in html
    assert "全部已提交且未取消" in html
    assert "导出全部 Excel" in html
    assert 'type="file"' not in html


def test_monthly_menu_only_for_business_admin(client, factory):
    data = factory()
    monthly_url = reverse("monthly:dashboard")

    client.force_login(data.initiator)
    html = client.get(reverse("core:home")).content.decode()
    assert f'href="{monthly_url}"' not in html
    assert "管理与分析" not in html

    grant_business_admin(data.outsider)
    client.force_login(data.outsider)
    html = client.get(reverse("core:home")).content.decode()
    assert f'href="{monthly_url}"' in html
    assert "财务分析" in html
    assert "管理与分析" in html


def test_monthly_stats_dimensions(finance_data):
    stats = finance_stats(MONTH)
    assert stats["has_data"] is True
    assert stats["month_label"] == "2026年11月"
    assert stats["kpis"]["requests"] == 2
    assert stats["kpis"]["travelers"] == 3
    # 测试库无城市标准：预估 = 交通费 × 出差人数 + 餐补 120 × 2 天 × 人数（300×2 + 500×1 + 240×3）。
    assert stats["kpis"]["estimate"] == Decimal("1820.00")
    assert stats["kpis"]["departments"] == 2

    traveler_dept = {row["label"]: row["count"] for row in stats["traveler_dept"]}
    assert traveler_dept == {"测试发起部门": 2, "测试费用部门": 1}
    # 出差占比按报告 EAS 金额归并；测试部门无下级，人员落在「部门直属」。
    dept_share = {(row["dept"], row["group"]): row["amount"] for row in stats["dept_share"]}
    assert dept_share == {
        ("测试发起部门", "部门直属"): Decimal("1200.00"),
        ("测试费用部门", "部门直属"): Decimal("600.00"),
    }
    # TOP10 项目按项目号归集，标签为「项目号 + 项目名称前 6 字」。
    project_top = {row["label"]: row["amount"] for row in stats["project_top"]}
    assert project_top == {
        "P-001 测试项目甲": Decimal("1400.00"),
        "P-002 测试项目乙": Decimal("400.00"),
    }
    type_rows = {row["label"]: (row["count"], row["amount"]) for row in stats["travel_type"]}
    assert type_rows == {"测试维保服务类": (2, Decimal("1820.00"))}

    # 图表数据与表格同源。
    assert stats["chart"]["traveler_dept"]["categories"] == ["测试发起部门", "测试费用部门"]
    assert stats["chart"]["traveler_dept"]["values"] == [2, 1]
    nodes = stats["chart"]["dept_share"]["nodes"]
    assert [node["name"] for node in nodes] == ["测试发起部门", "测试费用部门"]
    assert nodes[0]["children"] == [{"name": "部门直属", "value": 1200.0, "share": "66.7%"}]
    assert stats["chart"]["project_top"]["categories"] == ["P-001 测试项目甲", "P-002 测试项目乙"]
    assert stats["chart"]["project_top"]["values"] == [1400.0, 400.0]


def test_monthly_dept_share_two_levels_and_project_top_other(factory):
    """矩形树图按二级部门 / 三级部门两级归并，TOP10 之外的项目并入「其他」。"""
    data = factory(mode=WorkflowMode.CHECK_ONLY, approved=False)
    group_a = Department.objects.create(code="TEST-D-G1", name="测试三级组甲", parent=data.dept)
    group_b = Department.objects.create(code="TEST-C-G1", name="测试三级组乙", parent=data.cost)
    member_a = User.objects.create(
        username="TEST-TRAVELER-GA",
        display_name="甲组人员",
        department=group_a,
        eligible_traveler=True,
    )
    member_b = User.objects.create(
        username="TEST-TRAVELER-GB",
        display_name="乙组人员",
        department=group_b,
        eligible_traveler=True,
    )
    for index in range(12):
        member = member_a if index % 2 == 0 else member_b
        req = make_request(
            data,
            initiator=data.initiator,
            kind=data.kind,
            travelers=[member],
            traffic="100.00",
            project_no=f"P{index:03d}",
            project_name=f"测试项目名称{index:02d}",
        )
        fill_reports(req, [(member, Decimal(1000 + index))])

    stats = finance_stats(MONTH)
    # 一级为二级部门，内块为三级组，金额取报告 EAS。
    dept_share = {(row["dept"], row["group"]): row["amount"] for row in stats["dept_share"]}
    assert dept_share == {
        ("测试发起部门", "测试三级组甲"): Decimal("6030.00"),
        ("测试费用部门", "测试三级组乙"): Decimal("6036.00"),
    }
    nodes = {node["name"]: node for node in stats["chart"]["dept_share"]["nodes"]}
    assert set(nodes) == {"测试发起部门", "测试费用部门"}
    assert nodes["测试发起部门"]["children"] == [
        {"name": "测试三级组甲", "value": 6030.0, "share": "50.0%"}
    ]

    # 12 个项目降序保留前 10，剩余 2 个合并为「其他」。
    top = stats["project_top"]
    assert len(top) == 11
    assert [row["amount"] for row in top[:10]] == [Decimal(1011 - index) for index in range(10)]
    assert top[0]["label"] == "P011 测试项目名称"
    assert top[-1]["label"] == "其他（2 个项目）"
    assert top[-1]["amount"] == Decimal("2001.00")
    assert stats["chart"]["project_top"]["values"][0] == 1011.0


def test_monthly_dashboard_renders_stats(client, finance_data):
    grant_business_admin(finance_data.outsider)
    client.force_login(finance_data.outsider)

    response = client.get(reverse("monthly:dashboard") + "?month=2026-11")
    html = response.content.decode()
    assert response.status_code == 200
    for fragment in ["1,820.00", "测试发起部门", "测试费用部门", "测试维保服务类", "100.0%"]:
        assert fragment in html
    # 草稿的 999 元与 12 月单据都不应出现在 11 月页面。
    assert "999.00" not in html
    assert "700.00" not in html
    for chart_id in [
        "chart-traveler-dept",
        "chart-dept-share",
        "chart-project-top",
        "chart-travel-type",
    ]:
        assert f'id="{chart_id}"' in html

    # 四个维度合并在同一张切换卡片内。
    for key in ["traveler", "dept_share", "project", "type"]:
        assert f'data-switch-tab="{key}"' in html
        assert f'data-switch-panel="{key}"' in html
    assert "switch-panels.js" in html
    for fragment in ["各部门出差占比", "TOP10项目", "P-001 测试项目甲"]:
        assert fragment in html

    # 无数据的月份回落到空态。
    empty = client.get(reverse("monthly:dashboard") + "?month=2026-05")
    assert empty.status_code == 200
    assert "2026年5月暂无已提交的出差单据" in empty.content.decode()


def test_monthly_export_all_and_single_block(client, finance_data):
    grant_business_admin(finance_data.outsider)
    client.force_login(finance_data.outsider)

    response = client.get(reverse("monthly:export") + "?month=2026-11")
    assert response.status_code == 200
    assert response["Content-Type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    book = openpyxl.load_workbook(BytesIO(response.content))
    assert book.sheetnames == [
        "概览",
        "各部门出差人次",
        "各部门出差占比",
        "TOP10项目",
        "各出差类型支出",
    ]
    sheet = book["各部门出差占比"]
    assert sheet["B5"].value == "测试发起部门 / 部门直属"
    assert float(sheet["C5"].value) == 1200.0
    projects = book["TOP10项目"]
    assert projects["B5"].value == "P-001 测试项目甲"
    assert float(projects["C5"].value) == 1400.0

    blocked = client.get(reverse("monthly:export") + "?month=2026-11&block=traveler_dept")
    assert blocked.status_code == 200
    single = openpyxl.load_workbook(BytesIO(blocked.content))
    assert single.sheetnames == ["概览", "各部门出差人次"]

    # 非法 block 参数回落为导出全部维度。
    fallback = openpyxl.load_workbook(
        BytesIO(client.get(reverse("monthly:export") + "?month=2026-11&block=other").content)
    )
    assert len(fallback.sheetnames) == 5


def test_monthly_export_default_deny(client, finance_data):
    client.force_login(finance_data.outsider)
    assert client.get(reverse("monthly:export") + "?month=2026-11").status_code == 403


def test_report_completion_stats_use_dispatch_rows(factory):
    """报告统计分母为二级审批后派发的报告行数，按出差人员所属预算部门归并。"""
    factory()
    stats = report_completion_stats()
    assert stats["has_data"] is True
    rows = {row["label"]: row for row in stats["departments"]}
    assert rows["测试发起部门"]["total"] == 2
    assert rows["测试发起部门"]["signed"] == 0
    assert rows["测试发起部门"]["pending"] == 2
    assert rows["测试发起部门"]["rate"] == 0
    assert rows["测试费用部门"]["total"] == 0
    assert stats["total"] == 2


def test_rejection_stats_sum_rejected_estimates(factory):
    """驳回单数取 REVISION 单据数，节约金额为这些单据的预估费用合计。"""
    data = factory(mode=WorkflowMode.APPROVAL, approved=False)
    req = make_request(
        data,
        initiator=data.initiator,
        kind=data.kind,
        travelers=[data.travelers[0]],
        traffic="300.00",
        status=Status.PENDING_COST_APPROVAL,
    )
    reject_cost(req, data.checker, "预算超支")
    stats = rejection_stats()
    # 测试库无城市费用标准，预估 = 交通费 × 人数 + 餐补 120 × 2 天 = 300 + 240。
    assert stats == {"count": 1, "amount": Decimal("540.00"), "amount_label": "540.00"}
    assert report_completion_stats()["has_data"] is False


def test_monthly_dashboard_renders_report_stats_and_control_effect(client, factory):
    data = factory()
    grant_business_admin(data.outsider)
    client.force_login(data.outsider)

    response = client.get(reverse("monthly:dashboard") + "?month=2026-11")
    html = response.content.decode()
    assert response.status_code == 200
    for fragment in [
        "出差报告统计",
        "管控成效",
        "驳回申请",
        "节约金额",
        "已完成",
        "份",
        "测试发起部门",
    ]:
        assert fragment in html
    # 右侧栏仅保留四个部门的竖排环形图，统计说明类卡片已移除。
    for fragment in ["统计口径", "导出说明", "EAS 导入"]:
        assert fragment not in html
    departments = response.context["report_stats"]["departments"]
    for index in range(len(departments)):
        assert f'id="chart-report-{index}"' in html
    assert 'id="chart-data-report-progress"' in html

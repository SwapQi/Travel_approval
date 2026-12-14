from decimal import Decimal

import pytest
from django.urls import reverse

from apps.budget.api import can_manage_budget, estimate, release, reserve, settle
from apps.budget.models import BudgetAudit, BudgetPool, MealAllowance, TravelStandard
from apps.core.api import City, Itinerary, Role, RoleCode, Status, User, transition
from apps.reports.api import dispatch, sign, submit_report


def add_standard(level, category, daily, long_stay="120.00"):
    # 迁移已为 A/B/C × MAJOR/OTHER 建好占位行，这里更新数值而不是重复创建。
    standard, _ = TravelStandard.objects.update_or_create(
        level=level,
        city_category=category,
        defaults={
            "daily_rate": Decimal(daily),
            "long_stay_rate": Decimal(long_stay),
        },
    )
    return standard


def add_segment(req, days, city="北京"):
    from datetime import timedelta

    city_obj = City.objects.get_or_create(name=city)[0]
    return Itinerary.objects.create(
        request=req,
        starts_on=req.starts_on,
        ends_on=req.starts_on + timedelta(days=days - 1),
        from_city=city_obj,
        to_city=city_obj,
        task="现场工作",
    )


@pytest.mark.django_db
def test_estimate_uses_segmented_days_for_major_city(factory):
    data = factory(count=1, approved=False)
    data.travelers[0].travel_level = "A"
    data.travelers[0].save(update_fields=["travel_level"])
    add_standard("A", "MAJOR", "550.00", "140.00")
    City.objects.update_or_create(name="北京", defaults={"is_major": True})

    add_segment(data.req, 15)
    # 15 天住宿标准 8250 + 餐补 15 × 120。
    assert estimate(data.req) == Decimal("10050.00")

    add_segment(data.req, 16)
    # 15 天全额 + 1 天 80%，再叠加 16 天餐补。
    assert estimate(data.req) == Decimal("10050.00") + Decimal("10610.00")

    add_segment(data.req, 31)
    # 15 天全额 + 15 天 80% + 1 天长差标准，再叠加 31 天餐补。
    assert estimate(data.req) == Decimal("10050.00") + Decimal("10610.00") + Decimal("18710.00")


@pytest.mark.django_db
def test_estimate_matches_major_city_with_trailing_shi(factory):
    data = factory(count=1, approved=False)
    data.travelers[0].travel_level = "C"
    data.travelers[0].save(update_fields=["travel_level"])
    add_standard("C", "MAJOR", "300.00")
    add_standard("C", "OTHER", "250.00")
    City.objects.update_or_create(name="北京市", defaults={"is_major": True})
    add_segment(data.req, 1, city="北京")

    assert estimate(data.req) == Decimal("420.00")


@pytest.mark.django_db
def test_estimate_adds_traffic_fee_per_person(factory):
    data = factory(count=2, approved=False)
    for person in data.travelers:
        person.travel_level = "C"
        person.save(update_fields=["travel_level"])
    add_standard("C", "OTHER", "250.00")
    add_segment(data.req, 1, city="苏州")
    data.req.traffic_fee = Decimal("100.00")
    data.req.save(update_fields=["traffic_fee"])

    assert estimate(data.req) == Decimal("940.00")


@pytest.mark.django_db
def test_reserve_and_release_are_idempotent(factory):
    data = factory(count=1, approved=False)
    data.travelers[0].travel_level = "C"
    data.travelers[0].save(update_fields=["travel_level"])
    add_standard("C", "OTHER", "250.00")
    add_segment(data.req, 1, city="苏州")
    pool = BudgetPool.objects.create(department=data.cost, total_budget=Decimal("10000.00"))

    first = reserve(data.req)
    second = reserve(data.req)
    assert first.estimate == second.estimate == Decimal("370.00")
    pool.refresh_from_db()
    assert pool.reserved_amount == Decimal("370.00")
    data.req.refresh_from_db()
    assert data.req.reserved_estimate == Decimal("370.00")

    release(data.req)
    release(data.req)
    pool.refresh_from_db()
    data.req.refresh_from_db()
    assert pool.reserved_amount == Decimal("0.00")
    assert data.req.reserved_estimate is None


@pytest.mark.django_db
def test_approval_reserves_and_cancel_releases(factory):
    data = factory(approved=False)
    data.travelers[0].travel_level = "C"
    data.travelers[0].save(update_fields=["travel_level"])
    data.travelers[1].travel_level = "C"
    data.travelers[1].save(update_fields=["travel_level"])
    add_standard("C", "OTHER", "250.00")
    add_segment(data.req, 2, city="苏州")
    pool = BudgetPool.objects.create(department=data.cost, total_budget=Decimal("10000.00"))

    transition(data.req, Status.APPROVED, data.initiator)
    data.req.refresh_from_db()
    pool.refresh_from_db()
    assert data.req.reserved_estimate == Decimal("1480.00")
    assert pool.reserved_amount == Decimal("1480.00")

    transition(data.req, Status.CANCELLED, data.initiator, "测试取消")
    data.req.refresh_from_db()
    pool.refresh_from_db()
    assert data.req.reserved_estimate is None
    assert pool.reserved_amount == Decimal("0.00")


@pytest.mark.django_db
def test_close_settles_reserved_into_spent(factory):
    """报告全部签署闭环后，在途预占按报告 EAS 金额转为已报销，重复结算幂等。"""
    data = factory(approved=False)
    add_segment(data.req, 2)
    transition(data.req, Status.APPROVED, data.initiator)
    dispatch(data.req)
    data.req.refresh_from_db()
    pool = BudgetPool.objects.get(department=data.cost)
    assert data.req.status == Status.REPORTING
    assert data.req.reserved_estimate == Decimal("480.00")
    assert pool.reserved_amount == Decimal("480.00")

    content = {"location": "测试地点", "matters": "完成任务", "eas_amount": "125.50"}
    for report in data.req.reports.select_related("traveler__user"):
        submit_report(report, report.traveler.user, content)
    for report in data.req.reports.select_related("traveler__user"):
        sign(report, data.leader, "同意")

    data.req.refresh_from_db()
    pool.refresh_from_db()
    assert data.req.status == Status.CLOSED
    assert data.req.reserved_estimate is None
    assert pool.reserved_amount == Decimal("0.00")
    assert pool.spent_amount == Decimal("251.00")

    # 已结算单据再次结算不重复计入。
    assert settle(data.req) == Decimal("0.00")
    pool.refresh_from_db()
    assert pool.spent_amount == Decimal("251.00")


@pytest.mark.django_db
def test_pool_alert_prefers_negative_over_threshold(factory):
    data = factory()
    pool = BudgetPool.objects.get(department=data.cost)
    pool.total_budget = Decimal("1000.00")
    pool.spent_amount = Decimal("1200.00")
    pool.threshold_amount = Decimal("100.00")
    pool.save()
    assert pool.alert == "negative"

    pool.spent_amount = Decimal("950.00")
    assert pool.alert == "threshold"

    pool.spent_amount = Decimal("100.00")
    assert pool.alert == "none"


@pytest.mark.django_db
def test_budget_backend_requires_cost_or_system_admin(factory, client):
    data = factory()
    client.force_login(data.outsider)
    assert client.get(reverse("budget:index")).status_code == 403

    role, _ = Role.objects.get_or_create(code=RoleCode.COST_STAFF, defaults={"name": "成本人员"})
    staff = User.objects.create(username="TEST-COST-STAFF", department=data.cost)
    staff.roles.add(role)
    assert can_manage_budget(staff) is True
    client.force_login(staff)
    response = client.get(reverse("budget:index"))
    assert response.status_code == 200
    assert "预算管理" in response.content.decode()


@pytest.mark.django_db
def test_budget_backend_merges_four_sections_into_switch_card(factory, client):
    """预算管理四个功能区合并在同一张卡片内，用一行分段按钮切换。"""
    data = factory()
    client.force_login(data.admin)
    response = client.get(reverse("budget:index"))
    assert response.status_code == 200
    html = response.content.decode()
    for key in ["pools", "standards", "cities", "logs"]:
        assert f'data-switch-tab="{key}"' in html
        assert f'data-switch-panel="{key}"' in html
    # 四个切换按钮放在不换行的分段控件里，保持同一行。
    assert "t-segmented-nowrap" in html
    assert "switch-panels.js" in html and "t-switch-card" in html


@pytest.mark.django_db
def test_budget_backend_updates_standard_and_records_audit(factory, client):
    data = factory()
    add_standard("C", "OTHER", "250.00")
    client.force_login(data.admin)
    standard = TravelStandard.objects.get(level="C", city_category="OTHER")

    response = client.post(
        reverse("budget:index"),
        {"action": "standards", f"daily_{standard.pk}": "260.00", f"long_{standard.pk}": "120.00"},
    )

    assert response.status_code == 302
    standard.refresh_from_db()
    assert standard.daily_rate == Decimal("260.00")
    assert BudgetAudit.objects.filter(action=BudgetAudit.Action.STANDARD_UPDATE).exists()


@pytest.mark.django_db
def test_budget_backend_updates_meal_allowance(factory, client):
    """餐补为后台维护的单行数据，调整后写入操作记录。"""
    data = factory()
    client.force_login(data.admin)
    html = client.get(reverse("budget:index")).content.decode()
    assert 'name="action" value="meal"' in html
    assert "餐补（元/人/天）" in html

    response = client.post(reverse("budget:index"), {"action": "meal", "daily_amount": "100.00"})
    assert response.status_code == 302
    assert MealAllowance.objects.get(pk=1).daily_amount == Decimal("100.00")
    assert BudgetAudit.objects.filter(action=BudgetAudit.Action.MEAL_UPDATE).exists()


@pytest.mark.django_db
def test_initiator_detail_shows_only_own_estimate(factory, client):
    data = factory(approved=False)
    data.travelers[0].travel_level = "C"
    data.travelers[0].save(update_fields=["travel_level"])
    add_standard("C", "OTHER", "250.00")
    add_segment(data.req, 1, city="苏州")
    BudgetPool.objects.create(
        department=data.cost,
        total_budget=Decimal("10000.00"),
        spent_amount=Decimal("5000.00"),
        threshold_amount=Decimal("999999.00"),
    )

    client.force_login(data.initiator)
    body = client.get(reverse("travel:detail", args=[data.req.pk])).content.decode()

    assert "本单预估" in body
    assert "部门可用余额" not in body
    assert "预警阈值" not in body
    assert "5000.00" not in body


@pytest.mark.django_db
def test_home_money_visibility_follows_roles(factory, client):
    data = factory()
    pool = BudgetPool.objects.get(department=data.cost)
    pool.total_budget = Decimal("20000.00")
    pool.spent_amount = Decimal("2000.00")
    pool.save()
    BudgetPool.objects.create(
        department=data.dept,
        total_budget=Decimal("9000.00"),
        spent_amount=Decimal("1000.00"),
    )

    # 普通员工只看本人所属部门的费用池，看不到其他部门的金额。
    client.force_login(data.initiator)
    response = client.get(reverse("core:home"))
    assert response.context["overview_scope"] == "department"
    series = response.context["overview_pool_series"]
    assert [row["name"] for row in series] == [data.dept.name]
    assert "8000.00" in response.content.decode()
    assert "18000.00" not in response.content.decode()
    assert "20000.00" not in response.content.decode()

    # 超级管理员看到事业部汇总与全部部门明细。
    client.force_login(data.admin)
    response = client.get(reverse("core:home"))
    assert response.context["overview_scope"] == "all"
    names = [row["name"] for row in response.context["overview_pool_series"]]
    assert names == ["事业部汇总", data.cost.name, data.dept.name]
    assert "18000.00" in response.content.decode()

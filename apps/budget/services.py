"""预算预估、预占释放与页面数据组装。"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

from django.db import transaction
from django.db.models import Sum

from apps.core.api import City, Itinerary, RoleCode, Traveler, TravelRequest, has_role

from .models import BudgetPool, CityCategory, MealAllowance, TravelStandard

CENTS = Decimal("0.01")
BASE_DAYS = 15
MID_DAYS = 15
LONG_AFTER_DAYS = 30
MID_RATE = Decimal("0.80")


@dataclass
class ReserveResult:
    """reserve 返回值：预估、扣后余额、预警级别。"""

    estimate: Decimal
    balance_after: Decimal
    alert: Literal["none", "negative", "threshold"] = "none"


def _money(value) -> Decimal:
    try:
        return Decimal(value or 0).quantize(CENTS)
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def _normalize_city(name: str) -> str:
    text = (name or "").strip()
    return text[:-1] if text.endswith("市") else text


def _major_city_names() -> set[str]:
    return {
        _normalize_city(name)
        for name in City.objects.filter(is_major=True).values_list("name", flat=True)
    }


def _standards() -> dict[tuple[str, str], TravelStandard]:
    return {(item.level, item.city_category): item for item in TravelStandard.objects.all()}


def _meal_daily() -> Decimal:
    """餐补为后台维护的单行数据；缺省按 0 处理。"""
    row = MealAllowance.objects.order_by("pk").first()
    return _money(row.daily_amount) if row else Decimal("0.00")


def _segment_amount(days: int, standard: TravelStandard) -> Decimal:
    """前 15 天全额、16–30 天 80%、超过 30 天按长差标准。"""
    if days <= 0:
        return Decimal("0.00")
    base_days = min(days, BASE_DAYS)
    mid_days = min(max(days - BASE_DAYS, 0), MID_DAYS)
    long_days = max(days - LONG_AFTER_DAYS, 0)
    total = Decimal(base_days) * standard.daily_rate
    total += Decimal(mid_days) * standard.daily_rate * MID_RATE
    total += Decimal(long_days) * standard.long_stay_rate
    return total


def _segment_total(
    level: str,
    city: str,
    days: int,
    standards: dict[tuple[str, str], TravelStandard],
    major: set[str],
    meal: Decimal,
) -> Decimal:
    """单人单段费用：餐补按自然日全额叠加，再叠加分段住宿标准。"""
    if days <= 0:
        return Decimal("0.00")
    total = Decimal(days) * meal
    category = CityCategory.MAJOR if _normalize_city(city) in major else CityCategory.OTHER
    standard = standards.get((level, category))
    if standard:
        total += _segment_amount(days, standard)
    return total


def estimate(req: TravelRequest) -> Decimal:
    """按每名出差人员级别、城市类别与分段天数计算预估，含餐补与交通费 × 人数。"""
    travelers = list(req.travelers.filter(removed_at__isnull=True).select_related("user"))
    if not travelers:
        return Decimal("0.00")
    segments = list(req.itineraries.all())
    standards = _standards()
    major = _major_city_names()
    meal = _meal_daily()
    total = Decimal("0.00")
    for traveler in travelers:
        level = traveler.user.travel_level or "C"
        for segment in segments:
            days = (segment.ends_on - segment.starts_on).days + 1
            total += _segment_total(level, segment.to_city.name, days, standards, major, meal)
    total += _money(req.traffic_fee) * len(travelers)
    return total.quantize(CENTS)


def _locked_pool(department_id, create: bool = True):
    pool = BudgetPool.objects.select_for_update().filter(department_id=department_id).first()
    if pool is None and create:
        pool = BudgetPool.objects.create(department_id=department_id)
    return pool


def _pool_of(department_id):
    return BudgetPool.objects.filter(department_id=department_id).first()


@transaction.atomic
def reserve(req: TravelRequest) -> ReserveResult:
    """最终审批通过时按最新预估预占；幂等，重复调用不重复扣减。"""
    locked = TravelRequest.objects.select_for_update().get(pk=req.pk)
    pool = _locked_pool(locked.cost_department_id)
    if locked.reserved_estimate is not None:
        if pool is None:
            pool = _locked_pool(locked.cost_department_id)
        return ReserveResult(
            estimate=locked.reserved_estimate,
            balance_after=pool.available,
            alert=pool.alert,
        )
    amount = estimate(locked)
    pool.reserved_amount = _money(pool.reserved_amount + amount)
    pool.save(update_fields=["reserved_amount", "updated_at"])
    TravelRequest.objects.filter(pk=locked.pk).update(reserved_estimate=amount)
    req.reserved_estimate = amount
    return ReserveResult(estimate=amount, balance_after=pool.available, alert=pool.alert)


@transaction.atomic
def release(req: TravelRequest) -> None:
    """释放旧预占：取消、改表重提前调用；无预占时为空操作。"""
    locked = TravelRequest.objects.select_for_update().get(pk=req.pk)
    amount = locked.reserved_estimate
    if amount is None:
        req.reserved_estimate = None
        return
    pool = _locked_pool(locked.cost_department_id, create=False)
    if pool is not None:
        pool.reserved_amount = _money(max(Decimal("0.00"), pool.reserved_amount - amount))
        pool.save(update_fields=["reserved_amount", "updated_at"])
    TravelRequest.objects.filter(pk=locked.pk).update(reserved_estimate=None)
    req.reserved_estimate = None


@transaction.atomic
def settle(req: TravelRequest) -> Decimal:
    """单据闭环结算：释放在途预占，按报告 EAS 差旅金额计入已报销。

    在途预占为审批表预算（交通费 + 出差标准 + 餐补），仅在未写完出差报告期间占用；
    全部报告签署、单据闭环后转换为实际 EAS 差旅金额。reserved_estimate 为空表示
    未预占或已结算，重复调用幂等。
    """
    from apps.reports.api import eas_total_of

    locked = TravelRequest.objects.select_for_update().get(pk=req.pk)
    reserved = locked.reserved_estimate
    if reserved is None:
        return Decimal("0.00")
    amount = eas_total_of(locked)
    pool = _locked_pool(locked.cost_department_id)
    if pool is not None:
        pool.reserved_amount = _money(max(Decimal("0.00"), pool.reserved_amount - reserved))
        pool.spent_amount = _money(pool.spent_amount + amount)
        pool.save(update_fields=["reserved_amount", "spent_amount", "updated_at"])
    TravelRequest.objects.filter(pk=locked.pk).update(reserved_estimate=None)
    req.reserved_estimate = None
    return amount


def _pool_payload(pool: BudgetPool | None) -> dict | None:
    if pool is None:
        return None
    available = _money(pool.available)
    percent = Decimal("0.00")
    if pool.total_budget > 0:
        percent = (available / pool.total_budget * 100).quantize(Decimal("0.01"))
    level = float(max(Decimal("3"), min(Decimal("97"), percent)))
    return {
        "name": pool.department.name,
        "total": _money(pool.total_budget),
        "spent": _money(pool.spent_amount),
        "reserved": _money(pool.reserved_amount),
        "available": available,
        "threshold_percent": pool.threshold_percent,
        "threshold_amount": pool.threshold_amount,
        "alert": pool.alert,
        "alert_label": {
            "none": "正常",
            "threshold": "低于预警线",
            "negative": "余额为负",
        }[pool.alert],
        "level": level,
    }


def panel_context(req: TravelRequest, level: Literal["full", "brief"]) -> dict:
    """详情页费用面板；brief 只给预估、人数与城市，不含任何余额字段。"""
    travelers = req.travelers.filter(removed_at__isnull=True)
    cities = list(dict.fromkeys(req.itineraries.values_list("to_city__name", flat=True)))
    payload = {
        "available": True,
        "level": level,
        "estimate": estimate(req),
        "people": travelers.count(),
        "cities": cities,
        "traffic_fee": _money(req.traffic_fee),
    }
    if level == "full":
        payload["pool"] = _pool_payload(_pool_of(req.cost_department_id))
        payload["reserved_estimate"] = _money(req.reserved_estimate)
    return payload


def pool_overview(department=None) -> dict:
    """费用池汇总与部门明细，含合计；只统计纳入预算的部门。"""
    pools = BudgetPool.objects.select_related("department").filter(department__budget_scope=True)
    if department is not None:
        pools = pools.filter(department=department)
    pools = pools.order_by("department__code")
    rows = []
    totals = {
        "total": Decimal("0.00"),
        "spent": Decimal("0.00"),
        "reserved": Decimal("0.00"),
        "available": Decimal("0.00"),
    }
    for pool in pools:
        payload = _pool_payload(pool)
        rows.append(payload)
        for key in totals:
            totals[key] += payload[key]
    totals["level"] = float(
        max(
            Decimal("3"),
            min(
                Decimal("97"),
                (totals["available"] / totals["total"] * 100).quantize(Decimal("0.01")),
            )
            if totals["total"] > 0
            else Decimal("0"),
        )
    )
    totals["alert"] = "none"
    if totals["available"] < 0:
        totals["alert"] = "negative"
    elif len(rows) == 1:
        # 单部门口径直接沿用该费用池自身的预警判定（含后台配置的阈值）。
        totals["alert"] = rows[0]["alert"]
    elif totals["total"] > 0 and (totals["available"] / totals["total"] * 100 < Decimal("20")):
        # 多部门汇总按 20% 水位线预警。
        totals["alert"] = "threshold"
    return {"total": totals, "rows": rows}


def alert_pools() -> list[dict]:
    """触发预警的费用池明细。"""
    return [row for row in pool_overview()["rows"] if row["alert"] in {"negative", "threshold"}]


def can_manage_budget(user) -> bool:
    return (
        user.is_authenticated
        and user.is_active
        and (
            user.is_superuser
            or has_role(user, RoleCode.SYSTEM_ADMIN)
            or has_role(user, RoleCode.COST_STAFF)
        )
    )


def can_view_money(user) -> bool:
    """首页金额可见性：管理、成本与审批类角色；纯出差人员不可见。"""
    if not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    return any(
        has_role(user, code)
        for code in (
            RoleCode.SYSTEM_ADMIN,
            RoleCode.COST_STAFF,
            RoleCode.CHECKER,
            RoleCode.COST_LEADER,
            RoleCode.BUSINESS_ADMIN,
        )
    )


def total_reserved() -> Decimal:
    return _money(
        TravelRequest.objects.filter(
            status__in=["APPROVED", "REPORTING", "CHANGING", "CLOSED"],
            reserved_estimate__isnull=False,
        ).aggregate(total=Sum("reserved_estimate"))["total"]
    )


def estimate_map(requests, cache: dict | None = None) -> dict:
    """批量预估：标准与主要城市只加载一次，人员行程各一次查询，逐单按 estimate 口径计算。

    入参为 TravelRequest 可迭代（通常是已筛选的查询集或列表），
    返回 ``{单据主键: 预估金额}``；金额口径与 estimate() 完全一致。
    ``cache`` 可跨调用复用（单据主键 → 金额），只补算缓存中缺失的单据。
    """
    requests = list(requests)
    result = {}
    if cache is not None:
        result = {req.pk: cache[req.pk] for req in requests if req.pk in cache}
    pending = [req for req in requests if req.pk not in result]
    if not pending:
        return result
    requests = pending
    standards = _standards()
    major = _major_city_names()
    meal = _meal_daily()
    travel_ids = [req.pk for req in requests]
    travelers_by_req: dict = {}
    for traveler in Traveler.objects.filter(
        request_id__in=travel_ids, removed_at__isnull=True
    ).select_related("user"):
        travelers_by_req.setdefault(traveler.request_id, []).append(traveler)
    segments_by_req: dict = {}
    for segment in Itinerary.objects.filter(request_id__in=travel_ids).order_by("starts_on"):
        segments_by_req.setdefault(segment.request_id, []).append(segment)
    for req in requests:
        travelers = travelers_by_req.get(req.pk, [])
        if not travelers:
            result[req.pk] = Decimal("0.00")
            continue
        segments = segments_by_req.get(req.pk, [])
        total = Decimal("0.00")
        for traveler in travelers:
            level = traveler.user.travel_level or "C"
            for segment in segments:
                days = (segment.ends_on - segment.starts_on).days + 1
                total += _segment_total(level, segment.to_city.name, days, standards, major, meal)
        total += _money(req.traffic_fee) * len(travelers)
        result[req.pk] = total.quantize(CENTS)
    if cache is not None:
        cache.update({req.pk: result[req.pk] for req in requests})
    return result


__all__ = [
    "ReserveResult",
    "estimate",
    "estimate_map",
    "reserve",
    "release",
    "settle",
    "panel_context",
    "pool_overview",
    "alert_pools",
    "can_manage_budget",
    "can_view_money",
]

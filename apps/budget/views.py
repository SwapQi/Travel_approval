"""预算后台：费用池与阈值、城市费用标准、主要城市、操作记录。"""

from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render

from apps.core.api import City, TravelLevel

from .forms import BudgetPoolForm, MajorCityForm
from .models import BudgetAudit, BudgetPool, MealAllowance, TravelStandard
from .services import can_manage_budget, pool_overview


def _guard(request):
    if not can_manage_budget(request.user):
        raise PermissionDenied


def _audit(actor, action, summary, detail=""):
    BudgetAudit.objects.create(actor=actor, action=action, summary=summary, detail=detail)


@login_required
def index(request):
    _guard(request)
    if request.method == "POST":
        return _handle_post(request)
    context = {
        "title": "预算管理",
        "overview": pool_overview(),
        "pools": BudgetPool.objects.select_related("department")
        .filter(department__budget_scope=True)
        .order_by("department__code"),
        "standards": TravelStandard.objects.order_by("level", "city_category"),
        "meal": MealAllowance.objects.order_by("pk").first(),
        "cities": City.objects.filter(is_major=True).order_by("name"),
        "city_form": MajorCityForm(),
        "audits": BudgetAudit.objects.select_related("actor")[:50],
        "levels": TravelLevel.choices,
    }
    return render(request, "budget/index.html", context)


@transaction.atomic
def _handle_post(request):
    action = request.POST.get("action")
    if action == "pool":
        return _update_pool(request)
    if action == "standards":
        return _update_standards(request)
    if action == "meal":
        return _update_meal(request)
    if action == "city-add":
        return _add_city(request)
    if action == "city-remove":
        return _remove_city(request)
    messages.error(request, "未知操作。")
    return redirect("budget:index")


def _update_pool(request):
    pool = get_object_or_404(BudgetPool, pk=request.POST.get("pool_id"))
    before = (pool.total_budget, pool.threshold_percent, pool.threshold_amount)
    form = BudgetPoolForm(request.POST, instance=pool)
    if not form.is_valid():
        messages.error(request, "预算或预警线填写有误，请检查后重试。")
        return redirect("budget:index")
    pool = form.save()
    _audit(
        request.user,
        BudgetAudit.Action.POOL_UPDATE,
        f"调整 {pool.department.name} 费用池",
        f"总预算 {before[0]} → {pool.total_budget}；"
        f"预警百分比 {before[1]} → {pool.threshold_percent}；"
        f"预警金额 {before[2]} → {pool.threshold_amount}；原因：{form.cleaned_data['reason']}",
    )
    messages.success(request, f"{pool.department.name} 费用池已更新。")
    return redirect("budget:index")


def _update_standards(request):
    changed = []
    # 只处理本次表单提交的行，未提交的标准保持原值。
    posted = [key.removeprefix("daily_") for key in request.POST if key.startswith("daily_")]
    for standard in TravelStandard.objects.filter(pk__in=posted):
        try:
            daily = Decimal(request.POST.get(f"daily_{standard.pk}", "")).quantize(Decimal("0.01"))
            long_stay = Decimal(request.POST.get(f"long_{standard.pk}", "")).quantize(
                Decimal("0.01")
            )
        except (InvalidOperation, TypeError):
            messages.error(request, "费用标准必须是有效金额。")
            return redirect("budget:index")
        if daily < 0 or long_stay < 0:
            messages.error(request, "费用标准不能为负数。")
            return redirect("budget:index")
        if standard.daily_rate != daily or standard.long_stay_rate != long_stay:
            changed.append(
                f"{standard}: {standard.daily_rate}/{standard.long_stay_rate} → {daily}/{long_stay}"
            )
            standard.daily_rate = daily
            standard.long_stay_rate = long_stay
            standard.save(update_fields=["daily_rate", "long_stay_rate", "updated_at"])
    if changed:
        _audit(
            request.user,
            BudgetAudit.Action.STANDARD_UPDATE,
            "调整城市费用标准",
            "；".join(changed),
        )
        messages.success(request, "城市费用标准已更新。")
    else:
        messages.info(request, "费用标准没有变化。")
    return redirect("budget:index")


def _update_meal(request):
    """维护每名出差人员每日餐补：单行数据，调整后写入操作记录。"""
    try:
        amount = Decimal(request.POST.get("daily_amount", "")).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError):
        messages.error(request, "餐补必须是有效金额。")
        return redirect("budget:index")
    if amount < 0:
        messages.error(request, "餐补不能为负数。")
        return redirect("budget:index")
    meal, _ = MealAllowance.objects.get_or_create(pk=1)
    if meal.daily_amount != amount:
        before = meal.daily_amount
        meal.daily_amount = amount
        meal.save(update_fields=["daily_amount", "updated_at"])
        _audit(
            request.user,
            BudgetAudit.Action.MEAL_UPDATE,
            "调整餐补标准",
            f"每人每日餐补 {before} → {amount}",
        )
        messages.success(request, "餐补标准已更新。")
    else:
        messages.info(request, "餐补标准没有变化。")
    return redirect("budget:index")


def _add_city(request):
    form = MajorCityForm(request.POST)
    if not form.is_valid():
        messages.error(request, "请从城市集合中选择尚未标记为主要城市的城市。")
        return redirect("budget:index")
    city = form.cleaned_data["city"]
    city.is_major = True
    city.save(update_fields=["is_major"])
    _audit(request.user, BudgetAudit.Action.CITY_ADD, f"新增主要城市 {city.name}")
    messages.success(request, f"已新增主要城市：{city.name}。")
    return redirect("budget:index")


def _remove_city(request):
    city = get_object_or_404(City, pk=request.POST.get("city_id"), is_major=True)
    city.is_major = False
    city.save(update_fields=["is_major"])
    _audit(request.user, BudgetAudit.Action.CITY_REMOVE, f"移出主要城市 {city.name}")
    messages.success(request, f"已将城市移出主要城市：{city.name}。")
    return redirect("budget:index")

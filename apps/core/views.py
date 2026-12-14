from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Prefetch, Q
from django.http import Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import get_template
from django.templatetags.static import static
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST

from .enums import RoleCode, TravelLevel
from .exceptions import BusinessRuleError
from .forms import (
    EmployeeForm,
    EmployeeImportForm,
    EmployeeLoginForm,
    IdentitySwitchForm,
    TravelLevelForm,
    WorkflowForm,
)
from .models import (
    AuditLog,
    Department,
    Notification,
    TravelType,
    User,
    WorkflowConfiguration,
)
from .selectors import (
    budget_department_of,
    city_candidates,
    has_role,
    reviewer_candidates,
)
from .services import (
    create_employee,
    delete_employee,
    import_employees,
    reset_employee_password,
    set_travel_level,
    switch_workflow,
    update_employee,
)


def _pending_tasks(user) -> list:
    """聚合费用审核、派差审批与报告待办，供工作台与总览共用。

    统一为两类展示：审批类显示「日期 · 出差牵头人」，填写报告显示「日期 · 项目名称」。
    """
    from apps.reports.api import pending_tasks_for as report_tasks
    from apps.travel.api import approval_tasks_for, check_tasks_for

    tasks = []
    for check in check_tasks_for(user):
        req = check.request
        tasks.append(
            {
                "kind": "approve",
                "label": "待我审批",
                "date": req.starts_on,
                "title": req.initiator.display_name or req.initiator.username,
                "url": reverse("travel:detail", args=[req.pk]),
            }
        )
    for req in approval_tasks_for(user):
        tasks.append(
            {
                "kind": "approve",
                "label": "待我审批",
                "date": req.starts_on,
                "title": req.initiator.display_name or req.initiator.username,
                "url": reverse("travel:detail", args=[req.pk]),
            }
        )
    for item in report_tasks(user):
        tasks.append(item)
    return tasks


def _can_view_overview(user) -> bool:
    """事业部总览独立页面仅对超级管理员与财务成本管理员开放。"""
    return bool(user.is_superuser or has_role(user, RoleCode.COST_STAFF))


def _pool_series(pool, *, summary_name="事业部汇总", include_summary=True):
    """把余额池数据转为含可用比例的序列；部门口径不额外生成汇总项。"""

    def percent(entry):
        total = entry["total"]
        if total and total > 0:
            return float((entry["available"] / total * 100).quantize(Decimal("0.1")))
        return 0.0

    rows = [{**row, "percent": percent(row)} for row in pool["rows"]]
    if not include_summary:
        return rows, (rows[0] if rows else None)
    total = pool["total"]
    summary = {
        **total,
        "name": summary_name,
        "alert_label": {
            "negative": "余额为负",
            "threshold": "低于预警线",
        }.get(total["alert"], "正常"),
        "threshold_amount": None,
        "threshold_percent": None,
        "percent": percent(total),
    }
    return [summary, *rows], summary


def _empty_pool() -> dict:
    """未维护部门的账号：给出空费用池，避免回退到全部部门数据。"""
    return {
        "total": {
            "total": Decimal("0.00"),
            "spent": Decimal("0.00"),
            "reserved": Decimal("0.00"),
            "available": Decimal("0.00"),
            "level": 0.0,
            "alert": "none",
        },
        "rows": [],
    }


def _empty_trend() -> dict:
    return {
        "months": [],
        "labels": [],
        "values": [],
        "unit": "万元",
        "has_data": False,
        "total_label": "0.00",
    }


def _greeting() -> str:
    """按北京时间返回问候语，仅用于工作台标题。"""
    hour = timezone.localtime().hour
    if hour < 6:
        return "夜深了"
    if hour < 11:
        return "早上好"
    if hour < 14:
        return "中午好"
    if hour < 18:
        return "下午好"
    return "晚上好"


@login_required
def home(request):
    from apps.budget.api import pool_overview
    from apps.monthly.api import finance_stats, trend_months
    from apps.reports.api import (
        ReportStatus,
        filled_in_month,
        own_reports,
        report_progress,
    )
    from apps.travel.api import my_requests

    user = request.user
    tasks = _pending_tasks(user)
    requests = my_requests(user)
    reports = own_reports(user)
    month_start = timezone.localdate().replace(day=1)
    if month_start.month == 12:
        next_month = month_start.replace(year=month_start.year + 1, month=1)
    else:
        next_month = month_start.replace(month=month_start.month + 1)
    report_stats = reports.aggregate(
        total=Count("id"),
        signed=Count("id", filter=Q(status=ReportStatus.SIGNED)),
    )
    report_count = report_stats["total"]
    signed_count = report_stats["signed"]
    request_stats = requests.aggregate(
        month=Count(
            "id",
            filter=Q(created_at__date__gte=month_start, created_at__date__lt=next_month),
        ),
        total=Count("id"),
    )

    all_scope = _can_view_overview(user)
    # 部门用户归并到其所属的预算统计部门，子部门同样展示上级部门费用池。
    department = None if all_scope else budget_department_of(user.department)
    overview_scope = "all" if all_scope else "department"
    # 财务分析与趋势共用同一份预估缓存，避免同批单据重复计算。
    estimate_cache: dict = {}
    if all_scope:
        overview = pool_overview()
        finance = finance_stats(estimate_cache=estimate_cache)
        trend = trend_months(6, end_month=finance["month"], estimate_cache=estimate_cache)
        series, summary = _pool_series(overview)
        scope_name = "事业部"
        overview_title = "事业部总览"
        overview_subtitle = "切换查看近 6 个月差旅费用趋势与各部门费用池运行状态。"
    elif department is None:
        overview = _empty_pool()
        finance = None
        trend = _empty_trend()
        series, summary = [], None
        scope_name = "本部门"
        overview_title = "本部门费用概览"
        overview_subtitle = "切换查看本部门近 6 个月差旅费用趋势与费用池运行状态。"
    else:
        overview = pool_overview(department=department)
        finance = finance_stats(department=department, estimate_cache=estimate_cache)
        trend = trend_months(
            6,
            end_month=finance["month"],
            department=department,
            estimate_cache=estimate_cache,
        )
        series, summary = _pool_series(
            overview, summary_name=department.name, include_summary=False
        )
        scope_name = department.name
        overview_title = "本部门费用概览"
        overview_subtitle = "切换查看本部门近 6 个月差旅费用趋势与本部门费用池运行状态。"

    # 事业部总览指标：本月已填申请单数量与已填报告数量。
    overview_month_requests = finance["kpis"]["requests"] if finance else 0
    overview_month_reports = filled_in_month(finance["month"]) if finance else 0
    ctx = {
        "tasks": tasks[:6],
        "task_count": len(tasks),
        "month_requests": request_stats["month"],
        "my_request_count": request_stats["total"],
        "report_count": report_count,
        "signed_count": signed_count,
        "month_progress": report_progress(user=user),
        "today": timezone.localdate(),
        "greeting": _greeting(),
        "show_overview_module": True,
        "can_open_overview": all_scope,
        "overview_scope": overview_scope,
        "overview_scope_name": scope_name,
        "overview_title": overview_title,
        "overview_subtitle": overview_subtitle,
        "overview_finance": finance,
        "overview_month_requests": overview_month_requests,
        "overview_month_reports": overview_month_reports,
        "overview_pool": overview["total"],
        "overview_pool_series": series,
        "overview_pool_percent": summary["percent"] if summary else 0.0,
        "overview_trend": trend,
        "pool_alerts": [row for row in overview["rows"] if row["alert"] != "none"],
    }
    return render(request, "core/home.html", ctx)


@login_required
def overview(request):
    """事业部总览独立页面：仅超级管理员与财务成本管理员。"""
    from apps.budget.api import pool_overview
    from apps.monthly.api import finance_stats, parse_month, trend_months
    from apps.reports.api import filled_in_month, report_progress

    if not _can_view_overview(request.user):
        raise PermissionDenied
    month = parse_month(request.GET.get("month"))
    # 财务分析与趋势共用同一份预估缓存，避免同批单据重复计算。
    estimate_cache: dict = {}
    finance = finance_stats(month, estimate_cache=estimate_cache)
    pool = pool_overview()
    alerts = [row for row in pool["rows"] if row["alert"] != "none"]
    series, summary = _pool_series(pool)
    tasks = _pending_tasks(request.user)
    ctx = {
        "finance": finance,
        "month_requests": finance["kpis"]["requests"],
        "month_reports": filled_in_month(finance["month"]),
        "pool_total": pool["total"],
        "pool_rows": pool["rows"],
        "pool_series": series,
        "pool_percent": summary["percent"],
        "pool_alerts": alerts,
        "trend": trend_months(6, end_month=finance["month"], estimate_cache=estimate_cache),
        "month_progress": report_progress(),
        "tasks": tasks[:6],
        "task_count": len(tasks),
    }
    return render(request, "core/overview.html", ctx)


@login_required
def profile(request):
    """我的账号：展示本人基础资料与修改密码入口。"""
    roles = request.user.roles.all().order_by("code")
    return render(request, "core/profile.html", {"roles": roles})


@login_required
def notifications(request):
    rows = Notification.objects.filter(user=request.user).values(
        "id", "message", "created_at", "read_at"
    )
    return render(
        request,
        "core/notifications.html",
        {"page": Paginator(rows, 30).get_page(request.GET.get("page"))},
    )


@login_required
@require_POST
def read_notification(request, pk):
    notice = get_object_or_404(Notification, pk=pk, user=request.user)
    if not notice.read_at:
        Notification.objects.filter(pk=notice.pk, user=request.user).update(read_at=timezone.now())
    return redirect("core:notifications")


@login_required
def workflow(request):
    if not request.user.is_active or not request.user.is_superuser:
        raise PermissionDenied
    current = WorkflowConfiguration.objects.select_related("current_version").first()
    form = WorkflowForm(
        request.POST or None,
        initial={"mode": current.current_version.mode} if current else None,
    )
    if request.method == "POST" and form.is_valid():
        switch_workflow(form.cleaned_data["mode"], request.user)
        messages.success(request, "流程配置已更新，在途及驳回重提单据不受影响。")
        return redirect("core:workflow")
    return render(
        request,
        "core/workflow.html",
        {
            "form": form,
            "current": str(current.current_version) if current else "未配置",
            **_admin_tabs(request.user, "workflow"),
        },
    )


@login_required
def accounts(request):
    if not (request.user.is_superuser or has_role(request.user, RoleCode.SYSTEM_ADMIN)):
        raise PermissionDenied
    records = (
        User.objects.select_related("department")
        .order_by("username")
        .values(
            "username",
            "display_name",
            "department__name",
            "department__parent__name",
            "department__parent__parent__name",
            "is_active",
        )
    )
    rows = []
    for record in records:
        department = record["department__name"]
        parent = record["department__parent__name"]
        grand = record["department__parent__parent__name"]
        # 二级组织：三级组织取上级，二级组织取自身；根节点或未挂接时留空。
        if not department or not parent:
            second_org = ""
        elif grand:
            second_org = parent
        else:
            second_org = department
        rows.append({**record, "second_org": second_org})
    return render(
        request,
        "core/accounts.html",
        {
            "page": Paginator(rows, 30).get_page(request.GET.get("page")),
            **_admin_tabs(request.user, "accounts"),
        },
    )


def _admin_tabs(user, active: str) -> dict:
    """后台管理页共享标签页，服务端按角色裁剪。"""
    tabs = []
    if user.is_superuser or has_role(user, RoleCode.SYSTEM_ADMIN):
        tabs.append({"url": "core:accounts", "label": "账号与角色", "name": "accounts"})
        tabs.append({"url": "core:reviewers", "label": "审批人配置", "name": "reviewers"})
    if user.is_superuser:
        tabs.append({"url": "core:employee-list", "label": "员工管理", "name": "employees"})
    if user.is_superuser or has_role(user, RoleCode.COST_STAFF):
        tabs.append({"url": "core:travel-levels", "label": "出差级别", "name": "levels"})
    if user.is_superuser or has_role(user, RoleCode.SYSTEM_ADMIN):
        tabs.append({"url": "core:audit-logs", "label": "操作日志", "name": "logs"})
    if user.is_superuser:
        tabs.append({"url": "core:workflow", "label": "费用审核流程", "name": "workflow"})
    return {"admin_tabs": tabs, "admin_tab_active": active}


AUDIT_ACTION_LABELS = {
    "core.employee.import": "员工批量导入",
    "core.employee.create": "新增员工",
    "core.employee.update": "编辑员工",
    "core.employee.delete": "删除员工",
    "core.employee.reset-password": "重置员工密码",
    "core.employee.level": "调整出差级别",
    "core.workflow.switch": "切换费用审核流程",
    "core.identity.switch": "切换演示身份",
    "core.reviewer.add": "添加审批人",
    "core.reviewer.remove": "移除审批人",
}

AUDIT_FIELD_LABELS = {
    "username": "工号",
    "display_name": "姓名",
    "position": "职位",
    "department": "部门",
    "travel_level": "出差级别",
    "eligible_traveler": "允许被填报",
    "is_active": "账号启用",
    "must_change_password": "首登改密",
    "roles": "固定角色",
}

AUDIT_TRUE_FALSE = {True: "是", False: "否"}


def _employee_page(request, extra_filters=None):
    """员工列表公共查询：工号精确或姓名模糊搜索，供维护与级别页复用。"""
    keyword = (request.GET.get("q") or "").strip()
    rows = User.objects.select_related("department").order_by("username")
    if keyword:
        rows = rows.filter(Q(username=keyword) | Q(display_name__icontains=keyword))
    if extra_filters is not None:
        rows = rows.filter(**extra_filters)
    page = Paginator(rows, 30).get_page(request.GET.get("page"))
    return keyword, page


def _require_employee_admin(request) -> None:
    if not request.user.is_superuser:
        raise PermissionDenied


@login_required
def employee_list(request):
    _require_employee_admin(request)
    keyword, page = _employee_page(request)
    return render(
        request,
        "core/employees.html",
        {"page": page, "keyword": keyword, **_admin_tabs(request.user, "employees")},
    )


@login_required
def employee_create(request):
    _require_employee_admin(request)
    form = EmployeeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = create_employee(form, request.user)
        messages.success(
            request,
            f"已新增员工 {user.display_name or user.username}，初始密码为工号，首次登录须修改密码。",
        )
        return redirect("core:employee-list")
    return render(
        request,
        "core/employee_form.html",
        {
            "form": form,
            "title": "新增员工",
            **_admin_tabs(request.user, "employees"),
        },
    )


@login_required
def employee_edit(request, pk):
    _require_employee_admin(request)
    employee = get_object_or_404(User, pk=pk)
    form = EmployeeForm(request.POST or None, instance=employee)
    if request.method == "POST" and form.is_valid():
        user = update_employee(form, request.user)
        messages.success(request, f"已更新员工 {user.display_name or user.username} 的资料。")
        return redirect("core:employee-list")
    return render(
        request,
        "core/employee_form.html",
        {
            "form": form,
            "employee": employee,
            "title": "编辑员工",
            **_admin_tabs(request.user, "employees"),
        },
    )


@login_required
@require_POST
def employee_delete(request, pk):
    _require_employee_admin(request)
    employee = get_object_or_404(User, pk=pk)
    try:
        delete_employee(employee, request.user)
    except BusinessRuleError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"已删除员工 {employee.username}。")
    return redirect("core:employee-list")


@login_required
@require_POST
def employee_reset_password(request, pk):
    _require_employee_admin(request)
    employee = get_object_or_404(User, pk=pk)
    reset_employee_password(employee, request.user)
    messages.success(
        request, f"已将 {employee.username} 的密码重置为工号，该员工下次登录须先修改密码。"
    )
    return redirect("core:employee-list")


@login_required
def employee_import(request):
    _require_employee_admin(request)
    form = EmployeeImportForm(request.POST or None, request.FILES or None)
    result = None
    if request.method == "POST" and form.is_valid():
        try:
            result = import_employees(form.cleaned_data["file"], request.user)
        except BusinessRuleError as error:
            form.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"导入完成：共 {result['total']} 行，新增 {result['created']} 人，"
                f"更新 {result['updated']} 人，跳过 {len(result['skipped'])} 行。",
            )
            form = EmployeeImportForm()
    return render(
        request,
        "core/employee_import.html",
        {"form": form, "result": result, **_admin_tabs(request.user, "employees")},
    )


@login_required
def travel_levels(request):
    if not (request.user.is_superuser or has_role(request.user, RoleCode.COST_STAFF)):
        raise PermissionDenied
    keyword, page = _employee_page(request)
    return render(
        request,
        "core/travel_levels.html",
        {
            "page": page,
            "keyword": keyword,
            "level_choices": TravelLevel.choices,
            **_admin_tabs(request.user, "levels"),
        },
    )


@login_required
@require_POST
def travel_level_save(request, pk):
    if not (request.user.is_superuser or has_role(request.user, RoleCode.COST_STAFF)):
        raise PermissionDenied
    employee = get_object_or_404(User, pk=pk)
    form = TravelLevelForm(request.POST)
    if form.is_valid():
        set_travel_level(employee, form.cleaned_data["travel_level"], request.user)
        messages.success(
            request,
            f"{employee.display_name or employee.username} 的出差级别已更新为"
            f" {employee.get_travel_level_display()}。",
        )
    else:
        messages.error(request, "出差级别无效，只能为 A、B、C。")
    return redirect("core:travel-levels")


REVIEWER_ROLE_NOTES = [
    {
        "name": "费用审核员",
        "duty": (
            "只处理被配置到的出差类型：可只读查验申请单与预算情况；"
            "费用审批模式下对单据作出同意或驳回，驳回退回到牵头人修改。"
        ),
    },
    {
        "name": "费用承担部门领导",
        "duty": (
            "负责本费用承担部门的派差审批（与牵头人部门领导无交集时），"
            "并逐份签署出差报告；集合内任一人处理即可。"
        ),
    },
    {
        "name": "业务管理员",
        "duty": "维护余额、阈值、部门领导集合与月度统计，查看财务分析，不参与具体单据审批。",
    },
    {
        "name": "财务预算管理员",
        "duty": (
            "维护费用标准、主要城市、费用池与员工出差级别，接收预算预警，查看财务分析与事业部总览。"
        ),
    },
    {
        "name": "系统管理员",
        "duty": "维护账号与角色、重置密码、基础数据与操作日志，并可配置本页的审批人名单。",
    },
]


def _reviewer_guard(user) -> None:
    """审批人配置仅向超级管理员与系统管理员开放。"""
    if user.is_superuser or has_role(user, RoleCode.SYSTEM_ADMIN):
        return
    raise PermissionDenied


def _person_card(user) -> dict:
    """审批人展示数据：姓名、工号、部门与岗位。"""
    return {
        "pk": str(user.pk),
        "code": user.username,
        "name": user.display_name or user.username,
        "department": user.department.name if user.department_id else "未维护部门",
        "position": user.position or "未维护岗位",
    }


@login_required
def reviewers(request):
    """后台审批人配置：按出差类型维护费用审核员，按费用承担部门维护领导。"""
    _reviewer_guard(request.user)
    person_queryset = User.objects.select_related("department").order_by("username")
    travel_types = (
        TravelType.objects.filter(active=True)
        .select_related("cost_department")
        .prefetch_related(Prefetch("checkers", queryset=person_queryset))
        .order_by("name")
    )
    departments = (
        Department.objects.filter(budget_scope=True)
        .prefetch_related(Prefetch("leaders", queryset=person_queryset))
        .order_by("name")
    )
    type_cards = [
        {
            "pk": str(kind.pk),
            "name": kind.name,
            "department": kind.cost_department.name if kind.cost_department_id else "未维护",
            "people": [_person_card(person) for person in kind.checkers.all() if person.is_active],
        }
        for kind in travel_types
    ]
    department_cards = [
        {
            "pk": str(dept.pk),
            "name": dept.name,
            "people": [_person_card(person) for person in dept.leaders.all() if person.is_active],
        }
        for dept in departments
    ]
    return render(
        request,
        "core/reviewers.html",
        {
            "role_notes": REVIEWER_ROLE_NOTES,
            "type_cards": type_cards,
            "department_cards": department_cards,
            **_admin_tabs(request.user, "reviewers"),
        },
    )


def _reviewer_target(post) -> tuple[str, object]:
    """解析审批人表单：type 走出差类型，dept 走费用承担部门。"""
    scope = post.get("scope", "")
    if scope == "type":
        return scope, get_object_or_404(TravelType, pk=post.get("target"), active=True)
    if scope == "dept":
        return scope, get_object_or_404(Department, pk=post.get("target"), budget_scope=True)
    raise Http404


@login_required
@require_POST
def reviewer_add(request):
    """把账号加入某出差类型的费用审核员或某费用承担部门的领导集合。"""
    _reviewer_guard(request.user)
    scope, target = _reviewer_target(request.POST)
    person = get_object_or_404(User, pk=request.POST.get("user"), is_active=True)
    role_label = "费用审核员" if scope == "type" else "费用承担部门领导"
    if scope == "type":
        target.checkers.add(person)
    else:
        target.leaders.add(person)
    AuditLog.objects.create(
        actor=request.user,
        action="core.reviewer.add",
        detail={
            "target": target.name,
            "role": role_label,
            "user": f"{person.display_name or person.username}（{person.username}）",
        },
    )
    messages.success(
        request,
        f"已添加 {person.display_name or person.username} 为 {target.name} 的{role_label}。",
    )
    return redirect("core:reviewers")


@login_required
@require_POST
def reviewer_remove(request):
    """从出差类型费用审核员或部门领导集合中移除账号。"""
    _reviewer_guard(request.user)
    scope, target = _reviewer_target(request.POST)
    person = get_object_or_404(User, pk=request.POST.get("user"))
    role_label = "费用审核员" if scope == "type" else "费用承担部门领导"
    if scope == "type":
        target.checkers.remove(person)
    else:
        target.leaders.remove(person)
    AuditLog.objects.create(
        actor=request.user,
        action="core.reviewer.remove",
        detail={
            "target": target.name,
            "role": role_label,
            "user": f"{person.display_name or person.username}（{person.username}）",
        },
    )
    messages.success(
        request, f"已移除 {person.display_name or person.username} 的{role_label}配置。"
    )
    return redirect("core:reviewers")


@login_required
def reviewer_search(request):
    """审批人搜索：全部有效账号，供配置页添加人员浮层使用。"""
    _reviewer_guard(request.user)
    return JsonResponse({"results": reviewer_candidates(request.GET.get("q", ""))})


@login_required
def city_search(request):
    """城市搜索：出差城市与主要城市维护共用的候选接口。"""
    return JsonResponse({"results": city_candidates(request.GET.get("q", ""))})


@login_required
def audit_logs(request):
    if not (request.user.is_superuser or has_role(request.user, RoleCode.SYSTEM_ADMIN)):
        raise PermissionDenied
    rows = AuditLog.objects.select_related("actor").order_by("-created_at", "-pk")
    page = Paginator(rows, 50).get_page(request.GET.get("page"))
    for log in page.object_list:
        log.action_label = AUDIT_ACTION_LABELS.get(log.action, log.action)
        detail = log.detail or {}
        log.target = detail.get("target") or ""
        before, after = detail.get("before"), detail.get("after")
        changes = []
        if isinstance(before, dict) or isinstance(after, dict):
            before, after = before or {}, after or {}
            for field in AUDIT_FIELD_LABELS:
                old, new = before.get(field), after.get(field)
                if old != new and (field in before or field in after):
                    changes.append(
                        {
                            "label": AUDIT_FIELD_LABELS[field],
                            "old": AUDIT_TRUE_FALSE.get(field, old)
                            if isinstance(old, bool)
                            else old,
                            "new": AUDIT_TRUE_FALSE.get(field, new)
                            if isinstance(new, bool)
                            else new,
                        }
                    )
        log.changes = changes
    return render(
        request,
        "core/audit_logs.html",
        {"page": page, **_admin_tabs(request.user, "logs")},
    )


@login_required
@require_POST
def switch_identity(request):
    if not settings.DEBUG or not settings.ENABLE_IDENTITY_SWITCH:
        raise PermissionDenied
    origin = request.session.get("identity_origin")
    admin = (
        User.objects.filter(pk=origin, is_active=True, is_superuser=True).first()
        if origin
        else request.user
    )
    if not admin or not admin.is_superuser:
        raise PermissionDenied
    form = IdentitySwitchForm(request.POST)
    if not form.is_valid():
        raise PermissionDenied
    # 演示身份只限 seed_demo 创建的账号，不能切换到真实人员。
    user = get_object_or_404(User, username=form.cleaned_data["employee_code"], is_active=True)
    if not user.username.startswith("DEMO-") and user.pk != admin.pk:
        raise PermissionDenied
    AuditLog.objects.create(
        actor=admin, action="core.identity.switch", detail={"target": str(user.pk)}
    )
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    request.session["identity_origin"] = str(admin.pk)
    return HttpResponseRedirect(reverse("core:home"))


class EmployeeLoginView(auth_views.LoginView):
    """工号登录：初始密码为工号的账号登录后强制先修改密码。"""

    template_name = "core/login.html"
    authentication_form = EmployeeLoginForm

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "login_date": timezone.localdate(),
                "login_background": static("core/ui/login-background.webp"),
                "login_background_small": static("core/ui/login-background-1024.webp"),
            }
        )
        return context

    def get_success_url(self):
        if self.request.user.must_change_password:
            return reverse("core:password-change")
        return super().get_success_url()


class EmployeePasswordChangeView(auth_views.PasswordChangeView):
    template_name = "core/password.html"
    success_url = reverse_lazy("core:home")

    def form_valid(self, form):
        response = super().form_valid(form)
        user = self.request.user
        if user.must_change_password:
            user.must_change_password = False
            user.save(update_fields=["must_change_password"])
        return response


def permission_denied(request, exception=None):
    return render(
        request, "core/error.html", {"code": 403, "message": "无权访问此页面。"}, status=403
    )


def not_found(request, exception=None):
    return render(request, "core/error.html", {"code": 404, "message": "页面不存在。"}, status=404)


def server_error(request):
    # 不传 request，防止数据库故障时导航上下文再次访问数据库。
    html = get_template("core/error.html").render(
        {"code": 500, "message": "暂时无法处理请求，请稍后重试。"}
    )
    return HttpResponse(html, status=500)

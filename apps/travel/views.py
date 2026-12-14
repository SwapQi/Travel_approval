"""travel 视图层 —— 贺皇（开发人员2）负责。"""

import json
from datetime import date
from urllib.parse import quote, urlparse

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from apps.budget.api import estimate, panel_context
from apps.core.api import (
    AlreadyHandled,
    BusinessRuleError,
    City,
    CostApproval,
    InvalidTransition,
    Itinerary,
    ProcessLog,
    Relation,
    RoleCode,
    Section,
    Status,
    Traveler,
    TravelRequest,
    WorkflowMode,
    approve_cost,
    budget_departments,
    comment_cost,
    cost_approvals_by,
    has_role,
    reject_cost,
    relations_of,
    sections_for,
    traveler_candidates,
    withdraw_request,
)
from apps.reports.api import management_report_rows, management_reports
from apps.reports.api import section_context as reports_section_context

from .forms import (
    ApprovalForm,
    CheckResultForm,
    ItineraryForms,
    RejectForm,
    RequestForm,
    TravelerForms,
)
from .models import ApprovalLog, CheckTask, ProjectReference
from .selectors import (
    approval_history_for,
    approval_tasks_for,
    can_approve,
    can_change,
    can_check,
    can_revise,
    check_tasks_for,
    management_requests,
    my_requests,
)
from .services import (
    approve,
    cancel,
    reject,
    save_application,
    save_change,
    start_change,
    submit,
    submit_change,
)
from .traffic import estimate_round_trip


def _page_context(page):
    return {
        "number": page.number,
        "pages": page.paginator.num_pages,
        "previous": page.previous_page_number() if page.has_previous() else None,
        "next": page.next_page_number() if page.has_next() else None,
    }


def _station_redirect(request, pk, *, fallback="travel:detail"):
    """审批动作完成后优先回到来源审批台，否则回到调用方指定的兜底页面。"""
    target = request.POST.get("next", "")
    parsed = urlparse(target)
    station_paths = {reverse("travel:check"), reverse("travel:approve-list")}
    if not parsed.netloc and parsed.path in station_paths:
        return redirect(target)
    if fallback == "travel:check":
        return redirect("travel:check")
    return redirect(fallback, pk=pk)


def _application_form(request, req=None, *, change=False):
    if not request.user.is_active or not request.user.department_id:
        raise PermissionDenied
    if not request.user.department.in_scope:
        raise PermissionDenied
    req = req or TravelRequest()
    data = request.POST if request.method == "POST" else None
    form = RequestForm(
        data,
        instance=req,
        initial=(
            {
                "contact_name": request.user.display_name or request.user.username,
                "contact_phone": request.user.phone,
            }
            if req._state.adding
            else None
        ),
    )
    itinerary_forms = ItineraryForms(data, instance=req, prefix="itineraries")
    # 变更页只展示当前人员；已移除人员保留在库中用于审计与报告关联。
    traveler_forms = TravelerForms(
        data,
        instance=req,
        prefix="travelers",
        queryset=(
            req.travelers.filter(removed_at__isnull=True).order_by("employee_code")
            if change
            else None
        ),
    )
    if request.method == "POST":
        action = request.POST.get("action")
        form_ok = form.is_valid()
        itinerary_ok = itinerary_forms.is_valid()
        traveler_ok = traveler_forms.is_valid()
        allowed = {"save-change", "submit-change"} if change else {"save", "submit"}
        if action not in allowed:
            form.add_error(None, "请选择保存或提交。")
        elif form_ok and itinerary_ok and traveler_ok:
            try:
                if change:
                    if action == "submit-change":
                        increased = submit_change(
                            form.instance,
                            request.user,
                            itinerary_forms,
                            traveler_forms,
                            reason=request.POST.get("change_reason", ""),
                        )
                    else:
                        save_change(form.instance, request.user, itinerary_forms, traveler_forms)
                else:
                    saved = save_application(
                        form.instance,
                        request.user,
                        itinerary_forms,
                        traveler_forms,
                        submit_now=action == "submit",
                    )
            except BusinessRuleError as exc:
                form.add_error(None, str(exc))
            else:
                if change:
                    if action == "submit-change":
                        messages.success(
                            request,
                            "变更后费用增加，已重新提交审批。"
                            if increased
                            else "变更后费用未增加，已自动通过并恢复到变更前状态。",
                        )
                        return redirect("travel:detail", pk=req.pk)
                    messages.success(request, "变更内容已保存，尚未提交。")
                    return redirect("travel:change-edit", pk=req.pk)
                messages.success(
                    request, "申请已提交审批。" if action == "submit" else "草稿已保存。"
                )
                return redirect("travel:detail", pk=saved.pk)
    dept_leaders = set(
        request.user.department.leaders.filter(is_active=True).values_list("pk", flat=True)
    )
    type_options = []
    for item in (
        form.fields["travel_type"]
        .queryset.select_related("cost_department")
        .prefetch_related("checkers", "cost_department__leaders")
    ):
        cost_leaders = [leader for leader in item.cost_department.leaders.all() if leader.is_active]
        type_options.append(
            {
                "pk": str(item.pk),
                "name": item.name,
                "department": item.cost_department.name,
                "checkers": "、".join(
                    str(checker) for checker in item.checkers.all() if checker.is_active
                )
                or "未配置费用审核员",
                "leaders": "、".join(str(leader) for leader in cost_leaders) or "未配置部门领导",
                "skip_leader": bool(dept_leaders & {leader.pk for leader in cost_leaders}),
            }
        )
    return render(
        request,
        "travel/application.html",
        {
            "title": "出差任务变更表" if change else "出差任务审批表",
            "form": form,
            "itinerary_forms": itinerary_forms,
            "traveler_forms": traveler_forms,
            "type_options": type_options,
            "project_options": list(ProjectReference.objects.values("project_no", "project_name")),
            "traffic_estimate_url": reverse("travel:traffic-fee-estimate"),
            "req": req if not req._state.adding else None,
            "change": change,
            # 牵头人仅看本单预估，不展示部门余额。
            "estimate": estimate(req) if req.pk else None,
        },
    )


@login_required
def traveler_search(request):
    """出差人员候选接口：姓名模糊搜索或工号精确搜索，仅范围内可填报员工。"""
    if (
        not request.user.is_active
        or not request.user.department_id
        or not request.user.department.in_scope
    ):
        raise PermissionDenied
    return JsonResponse({"results": traveler_candidates(request.GET.get("q", ""))})


@login_required
@require_POST
def traffic_fee_estimate(request):
    """按行程即时试算 1 人往返交通费，供审批单前端自动填入。

    请求体为 JSON：``departure_city`` 为出发城市主键，``rows`` 为行程数组，
    每项含 ``from_city``/``to_city``（城市主键）与 ``starts_on``/``ends_on``。
    任一条件不满足（缺城市、日期已过、取价失败）时返回 ``ok=False`` 与说明，
    前端保留人工/上次金额。
    """
    if (
        not request.user.is_active
        or not request.user.department_id
        or not request.user.department.in_scope
    ):
        raise PermissionDenied
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"ok": False, "total": "0.00", "legs": [], "error": "请求格式错误"})
    today = timezone.localdate()
    city_map = {str(city.pk): city for city in City.objects.filter(active=True)}
    rows = []
    for item in payload.get("rows") or []:
        try:
            from_city = city_map[str(item.get("from_city"))]
            to_city = city_map[str(item.get("to_city"))]
        except KeyError:
            return JsonResponse(
                {"ok": False, "total": "0.00", "legs": [], "error": "请先选择行程城市"}
            )
        start = parse_date(str(item.get("starts_on") or ""))
        end = parse_date(str(item.get("ends_on") or "")) or start
        if not start or not end:
            return JsonResponse(
                {"ok": False, "total": "0.00", "legs": [], "error": "请先填写行程日期"}
            )
        if start < today or end < today:
            return JsonResponse(
                {"ok": False, "total": "0.00", "legs": [], "error": "行程日期不能早于今天"}
            )
        rows.append(
            {"from_city": from_city, "to_city": to_city, "starts_on": start, "ends_on": end}
        )
    departure = city_map.get(str(payload.get("departure_city") or ""))
    result = estimate_round_trip(departure, rows)
    return JsonResponse(
        {
            "ok": result["ok"],
            "total": str(result["total"]),
            "legs": result["legs"],
            "error": result["error"],
        }
    )


@login_required
def create(request):
    return _application_form(request)


@login_required
def edit(request, pk):
    """只允许牵头人修改草稿或驳回待修改的整张审批书。"""
    req = get_object_or_404(TravelRequest, pk=pk)
    if req.initiator_id != request.user.pk or req.status not in {Status.DRAFT, Status.REVISION}:
        raise PermissionDenied
    return _application_form(request, req)


@login_required
@require_POST
def change_request_view(request, pk):
    """牵头人对一级或两级审批通过后的单据发起变更申请。"""
    req = get_object_or_404(TravelRequest, pk=pk)
    try:
        start_change(req, request.user, request.POST.get("reason", ""))
    except PermissionDenied:
        messages.error(request, "无权限执行此操作。")
        return redirect("travel:detail", pk=pk)
    except (BusinessRuleError, AlreadyHandled, InvalidTransition) as exc:
        messages.error(request, str(exc))
        return redirect("travel:detail", pk=pk)
    messages.success(request, "已进入变更申请，请修改后提交。")
    return redirect("travel:change-edit", pk=pk)


@login_required
def change_edit_view(request, pk):
    """变更申请编辑页；仅牵头人且单据处于变更申请中可进入。"""
    req = get_object_or_404(TravelRequest, pk=pk)
    if req.initiator_id != request.user.pk or req.status != Status.CHANGING:
        raise PermissionDenied
    return _application_form(request, req, change=True)


@login_required
def mine(request):
    rows = my_requests(request.user)
    page = Paginator(rows, 30).get_page(request.GET.get("page"))
    return render(
        request,
        "travel/list.html",
        {
            "title": "我发起的",
            "subtitle": "仅展示最近 3 个月的申请；草稿、已驳回与变更中的单据可直接继续填写。",
            "pagination": _page_context(page),
            "requests": page,
        },
    )


@login_required
def check(request):
    """审批台（费用审核）：待审批与已审批记录两个视图。"""
    tab = "history" if request.GET.get("tab") == "history" else "pending"
    pending = check_tasks_for(request.user)
    # 两个页签的计数都直接用 QuerySet 聚合，不再物化整表。
    pending_count = pending.count()
    if tab == "history":
        records = cost_approvals_by(request.user)
        history_count = records.count()
        page = Paginator(records, 30).get_page(request.GET.get("page"))
    else:
        history_count = cost_approvals_by(request.user).count()
        page = Paginator(pending, 30).get_page(request.GET.get("page"))
    return render(
        request,
        "travel/check.html",
        {
            "title": "审批台（费用审核）",
            "subtitle": "核对费用信息后直接审批或驳回；已进入派差环节的单据可完成只读查验。",
            "tab": tab,
            "pending_count": pending_count,
            "history_count": history_count,
            "pagination": _page_context(page),
            "tasks": page if tab == "pending" else None,
            "history": page if tab == "history" else None,
        },
    )


@login_required
def approve_list(request):
    """审批台（派差审批）：待审批与已审批记录两个视图。"""
    tab = "history" if request.GET.get("tab") == "history" else "pending"
    rows = approval_tasks_for(request.user)
    records = approval_history_for(request.user)
    if tab == "history":
        page = Paginator(records, 30).get_page(request.GET.get("page"))
    else:
        page = Paginator(rows, 30).get_page(request.GET.get("page"))
    return render(
        request,
        "travel/approve_list.html",
        {
            "title": "审批台（派差审批）",
            "subtitle": "费用审核已通过，等待您审批派差。",
            "tab": tab,
            "pending_count": rows.count(),
            "history_count": records.count(),
            "pagination": _page_context(page),
            "requests": page if tab == "pending" else None,
            "history": page if tab == "history" else None,
        },
    )


def _approval_path(req):
    """构造右栏审批路径节点，标注已完成 / 当前 / 待办 / 自动跳过。"""
    status = req.status
    mode = req.workflow_version.mode if req.workflow_version else WorkflowMode.APPROVAL
    cost_leaders = set(
        req.cost_department.leaders.filter(is_active=True).values_list("pk", flat=True)
    )
    dept_leaders = set(
        req.initiator_department.leaders.filter(is_active=True).values_list("pk", flat=True)
    )
    auto_skip = bool(cost_leaders & dept_leaders)
    # 变更申请中按变更前状态推断已完成环节，并单独插入「变更编辑中」节点。
    base = req.change_from_status if status == Status.CHANGING else status
    if base == Status.REVISION:
        base = Status.DRAFT
    rank = {
        Status.DRAFT: 0,
        Status.PENDING_COST_APPROVAL: 1,
        Status.PENDING_APPROVAL: 2,
        Status.APPROVED: 3,
        Status.REPORTING: 4,
        Status.CLOSED: 5,
    }.get(base, 0)
    cancelled = status == Status.CANCELLED
    nodes = []

    if cancelled:
        nodes.append({"label": "提交申请", "state": "todo", "note": "单据已取消"})
    elif status in {Status.DRAFT, Status.REVISION}:
        note = "等待牵头人提交" if status == Status.DRAFT else "已驳回，修改后重新提交"
        nodes.append({"label": "提交申请", "state": "current", "note": note})
    else:
        note = req.submitted_at.strftime("%Y-%m-%d %H:%M") if req.submitted_at else ""
        nodes.append({"label": "提交申请", "state": "done", "note": note})

    if cancelled:
        nodes.append({"label": "费用审核", "state": "todo", "note": ""})
    elif mode == WorkflowMode.CHECK_ONLY:
        nodes.append(
            {"label": "费用审核", "state": "skipped", "note": "只读查验模式，无需费用审批"}
        )
    elif rank >= 2:
        nodes.append({"label": "费用审核", "state": "done", "note": ""})
    elif rank == 1:
        note = "变更提交后按费用判断是否重审" if status == Status.CHANGING else "等待费用审核员处理"
        nodes.append(
            {
                "label": "费用审核",
                "state": "todo" if status == Status.CHANGING else "current",
                "note": note,
            }
        )
    else:
        nodes.append({"label": "费用审核", "state": "todo", "note": ""})

    if cancelled:
        nodes.append({"label": "派差审批", "state": "todo", "note": ""})
    elif auto_skip:
        nodes.append(
            {
                "label": "派差审批",
                "state": "skipped",
                "note": "牵头人部门与费用部门领导交集非空，自动跳过",
            }
        )
    elif rank >= 3:
        nodes.append({"label": "派差审批", "state": "done", "note": ""})
    elif rank == 2:
        note = (
            "变更提交后按费用判断是否重审"
            if status == Status.CHANGING
            else "等待费用承担部门领导审批"
        )
        nodes.append(
            {
                "label": "派差审批",
                "state": "todo" if status == Status.CHANGING else "current",
                "note": note,
            }
        )
    else:
        nodes.append({"label": "派差审批", "state": "todo", "note": ""})

    if cancelled:
        nodes.append({"label": "差前通过", "state": "todo", "note": ""})
    else:
        nodes.append({"label": "差前通过", "state": "done" if rank >= 3 else "todo", "note": ""})

    if cancelled:
        nodes.append({"label": "报告填写与闭环", "state": "todo", "note": "单据已取消，报告作废"})
    elif rank >= 5:
        nodes.append({"label": "报告填写与闭环", "state": "done", "note": "全部报告已签署"})
    elif rank >= 3:
        note = (
            "变更完成后继续" if status == Status.CHANGING else "出差人员填写报告，部门领导逐份签署"
        )
        nodes.append(
            {
                "label": "报告填写与闭环",
                "state": "todo" if status == Status.CHANGING else "current",
                "note": note,
            }
        )
    else:
        nodes.append({"label": "报告填写与闭环", "state": "todo", "note": ""})

    if status == Status.CHANGING:
        nodes.insert(
            1,
            {
                "label": "变更编辑中",
                "state": "current",
                "note": "整单冻结；费用增加重走审批，未增加自动恢复",
            },
        )
        for node in nodes:
            if node["label"] != "变更编辑中" and node["state"] == "current":
                node["state"] = "todo"
    return nodes


@login_required
def detail(request, pk):
    # 详情页一次性取齐关联数据，避免模板逐段查询。
    req = get_object_or_404(
        TravelRequest.objects.select_related(
            "initiator",
            "travel_type",
            "cost_department",
            "initiator_department",
            "workflow_version",
        ).prefetch_related(
            Prefetch("itineraries", queryset=Itinerary.objects.order_by("starts_on")),
            Prefetch(
                "travelers",
                queryset=Traveler.objects.filter(removed_at__isnull=True),
                to_attr="current_travelers",
            ),
            Prefetch("check_tasks", queryset=CheckTask.objects.select_related("checker")),
            Prefetch("costapproval_set", queryset=CostApproval.objects.select_related("actor")),
            Prefetch("approval_logs", queryset=ApprovalLog.objects.select_related("actor")),
            Prefetch("logs", queryset=ProcessLog.objects.select_related("actor")),
        ),
        pk=pk,
    )
    sections = sections_for(request.user, req)
    if not sections:
        raise PermissionDenied

    # 组装面板
    frozen = req.status == Status.CHANGING
    relations = relations_of(request.user, req)
    ctx = {
        "req": req,
        "sections": sections,
        "Section": Section,  # 模板里做 if 判断用
        "frozen": frozen,
        "current_travelers": req.current_travelers,
        "can_submit": can_revise(request.user, req),
        "can_withdraw": req.initiator_id == request.user.pk
        and req.status
        in {
            Status.REVISION,
            Status.PENDING_COST_APPROVAL,
            Status.PENDING_APPROVAL,
            Status.CHANGING,
        },
        "can_approve": can_approve(request.user, req),
        "can_check": can_check(request.user, req),
        "can_cost_approve": req.status == Status.PENDING_COST_APPROVAL
        and Relation.CHECKER in relations,
        # 查验按钮只在只读查验模式下推进流程；费用审批模式以「费用审核同意/驳回」为准。
        "check_form_enabled": not (
            req.workflow_version and req.workflow_version.mode == WorkflowMode.APPROVAL
        ),
        "can_cancel": req.initiator_id == request.user.pk
        and req.status in {Status.APPROVED, Status.REPORTING},
        "can_change": can_change(request.user, req),
        "can_continue_change": frozen and req.initiator_id == request.user.pk,
        "approval_path": _approval_path(req),
        # 费用池预览仅展示归属与启用情况，不含任何金额；纯出差人员不展示。
        "show_budget_preview": Relation.INITIATOR in relations
        or Section.BUDGET_BRIEF in sections
        or Section.BUDGET_FULL in sections,
    }

    if Section.BUDGET_FULL in sections:
        ctx["budget_full"] = panel_context(req, level="full")
    if Section.BUDGET_BRIEF in sections:
        ctx["budget_brief"] = panel_context(req, level="brief")
    if (
        ctx["show_budget_preview"]
        and Section.BUDGET_FULL not in sections
        and Section.BUDGET_BRIEF not in sections
    ):
        # 牵头人只有本单预估，不含任何部门余额。
        ctx["self_estimate"] = estimate(req)

    # reports section_context
    reports_ctx = reports_section_context(req, request.user)
    ctx.update(reports_ctx)

    return render(request, "travel/detail.html", ctx)


@login_required
@require_POST
def submit_request(request, pk):
    req = get_object_or_404(TravelRequest, pk=pk)
    if req.initiator_id != request.user.pk:
        raise PermissionDenied
    try:
        submit(req, request.user)
        messages.success(request, "已提交。")
    except (BusinessRuleError, AlreadyHandled) as exc:
        messages.error(request, str(exc))
    return redirect("travel:detail", pk=pk)


@login_required
@require_POST
def cost_approve_request(request, pk):
    """费用审核员：费用审批通过。"""
    req = get_object_or_404(TravelRequest, pk=pk)
    try:
        comment = request.POST.get("comment", "").strip()
        approve_cost(req, request.user, comment=comment)
        messages.success(request, "费用审批通过。")
    except PermissionDenied:
        messages.error(request, "无权限执行此操作。")
    except (BusinessRuleError, AlreadyHandled) as exc:
        messages.error(request, str(exc))
    return _station_redirect(request, pk)


@login_required
@require_POST
def cost_reject_request(request, pk):
    """费用审核员填写理由后驳回申请。"""
    req = get_object_or_404(TravelRequest, pk=pk)
    form = RejectForm(request.POST)
    if not form.is_valid():
        messages.error(request, "驳回必须填写原因。")
    else:
        try:
            reject_cost(req, request.user, form.cleaned_data["reason"])
            messages.success(request, "已驳回给出差牵头人修改。")
        except (BusinessRuleError, AlreadyHandled) as exc:
            messages.error(request, str(exc))
    return _station_redirect(request, pk)


@login_required
@require_POST
def cost_comment_request(request, pk):
    """费用审核员独立评论，不改变审批状态。"""
    req = get_object_or_404(TravelRequest, pk=pk)
    try:
        comment_cost(req, request.user, request.POST.get("comment", ""))
        messages.success(request, "评论已保存。")
    except (BusinessRuleError, AlreadyHandled) as exc:
        messages.error(request, str(exc))
    return redirect("travel:detail", pk=pk)


@login_required
@require_POST
def withdraw_request_view(request, pk):
    """牵头人撤回尚在审批中的单据。"""
    req = get_object_or_404(TravelRequest, pk=pk)
    try:
        withdraw_request(req, request.user)
        messages.success(request, "申请已撤回，整单已取消；如需出差请重新填写申请。")
    except (BusinessRuleError, AlreadyHandled, InvalidTransition) as exc:
        messages.error(request, str(exc))
    return redirect("travel:detail", pk=pk)


@login_required
@require_POST
def cancel_request_view(request, pk):
    """牵头人取消已通过或报告中的单据；原因必填，报告全部作废。"""
    req = get_object_or_404(TravelRequest, pk=pk)
    try:
        cancel(req, request.user, request.POST.get("reason", ""))
        messages.success(request, "单据已取消出差，相关报告已作废。")
    except PermissionDenied:
        messages.error(request, "无权限执行此操作。")
    except (BusinessRuleError, AlreadyHandled, InvalidTransition) as exc:
        messages.error(request, str(exc))
    return redirect("travel:detail", pk=pk)


@login_required
@require_POST
def approve_request(request, pk):
    """费用承担部门领导：派差审批通过。"""
    req = get_object_or_404(TravelRequest, pk=pk)
    form = ApprovalForm(request.POST)
    if form.is_valid():
        try:
            approve(req, request.user, comment=form.cleaned_data["comment"])
            messages.success(request, "已通过。")
        except PermissionDenied:
            messages.error(request, "无权限执行此操作。")
        except (BusinessRuleError, AlreadyHandled) as exc:
            messages.error(request, str(exc))
    else:
        messages.error(request, "审批意见格式不正确，请重试。")
    return _station_redirect(request, pk)


@login_required
@require_POST
def reject_request(request, pk):
    """费用承担部门领导：派差审批驳回。"""
    req = get_object_or_404(TravelRequest, pk=pk)
    form = RejectForm(request.POST)
    if form.is_valid():
        try:
            reject(req, request.user, form.cleaned_data["reason"])
            messages.success(request, "已驳回。")
        except PermissionDenied:
            messages.error(request, "无权限执行此操作。")
        except (BusinessRuleError, AlreadyHandled) as exc:
            messages.error(request, str(exc))
    return _station_redirect(request, pk)


XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _management_guard(user) -> None:
    """单据管理与项目管理仅向超级管理员与财务预算管理员开放。"""
    if user.is_superuser or has_role(user, RoleCode.COST_STAFF):
        return
    raise PermissionDenied


def _parse_date(value):
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _management_filters(request) -> dict:
    """解析单据管理的公共筛选条件，非法日期按未填写处理。"""
    department = request.GET.get("department", "")
    return {
        "date_from": _parse_date(request.GET.get("date_from", "")),
        "date_to": _parse_date(request.GET.get("date_to", "")),
        "department_id": int(department) if department.isdigit() else None,
        "project_name": request.GET.get("project_name", "").strip(),
        "project_no": request.GET.get("project_no", "").strip(),
    }


def _filters_query(request) -> str:
    """筛选条件查询串：用于页签和导出链接复用，不含分页与页签参数。"""
    params = request.GET.copy()
    params.pop("page", None)
    params.pop("tab", None)
    return params.urlencode()


@login_required
def management(request):
    """财务成本管理员与超级管理员：查看全部申请审批表与出差报告。"""
    _management_guard(request.user)
    filters = _management_filters(request)
    tab = "reports" if request.GET.get("tab") == "reports" else "requests"
    request_count = management_requests(filters).count()
    report_count = management_reports(filters).count()
    request_page = report_page = None
    if tab == "reports":
        report_page = Paginator(management_report_rows(filters), 30).get_page(
            request.GET.get("page")
        )
    else:
        request_page = Paginator(management_requests(filters), 30).get_page(request.GET.get("page"))
    return render(
        request,
        "travel/management.html",
        {
            "title": "单据管理",
            "subtitle": (
                "查看全部出差申请审批表与出差报告，含流程审批信息；"
                "可按时间、费用承担部门、项目名称与项目号筛选并导出 Excel。"
            ),
            "tab": tab,
            "filters": filters,
            # 筛选口径为 4 个费用承担部门，与单据的实际费用承担部门一致。
            "departments": budget_departments().order_by("name"),
            "filters_query": _filters_query(request),
            "request_count": request_count,
            "report_count": report_count,
            "request_page": request_page,
            "report_page": report_page,
        },
    )


@login_required
def management_detail(request, pk):
    """管理端只读详情：一次展示审批表、流程审批信息与全部出差报告内容。"""
    _management_guard(request.user)
    req = get_object_or_404(
        management_requests({"request_id": pk}).prefetch_related(
            Prefetch("itineraries", queryset=Itinerary.objects.order_by("starts_on")),
            Prefetch(
                "travelers",
                queryset=Traveler.objects.filter(removed_at__isnull=True).order_by("employee_code"),
            ),
            Prefetch("logs", queryset=ProcessLog.objects.select_related("actor")),
        ),
        pk=pk,
    )
    return render(
        request,
        "travel/management_detail.html",
        {
            "title": f"单据详情（{req.request_no or '草稿'}）",
            "req": req,
            "reports": management_report_rows({"request_id": pk}),
        },
    )


def _project_rows(post):
    """把弹窗提交的多行项目号与项目名称整理成列表，保留原始顺序。"""
    project_nos = post.getlist("project_no")
    project_names = post.getlist("project_name")
    rows = []
    for index, project_no in enumerate(project_nos):
        project_name = project_names[index] if index < len(project_names) else ""
        rows.append({"project_no": project_no.strip(), "project_name": project_name.strip()})
    return rows


def _bulk_project_error(rows):
    """校验批量新增的项目行；返回错误文案，全部合法时返回空字符串。

    只对项目号做重复校验（库内已有 + 本批次内），项目名称仅检查是否填写。
    """
    kept = [row for row in rows if row["project_no"] or row["project_name"]]
    if not kept:
        return "请至少填写一行项目号和项目名称。"
    for row in kept:
        if not row["project_no"]:
            return "存在未填写项目号的行，请补全或删除该行。"
        if not row["project_name"]:
            return f"项目号「{row['project_no']}」未填写项目名称。"
    existing = {
        no.casefold() for no in ProjectReference.objects.values_list("project_no", flat=True)
    }
    seen = set()
    for row in kept:
        key = row["project_no"].casefold()
        if key in existing or key in seen:
            return f"项目号「{row['project_no']}」已存在，请修改后重试。"
        seen.add(key)
    return ""


@login_required
def projects(request):
    """财务预算管理员与超级管理员：查看并批量维护项目号与项目名称对照。"""
    _management_guard(request.user)
    form_rows = [{"project_no": "", "project_name": ""}]
    form_error = ""
    open_modal = False
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "add":
            form_rows = _project_rows(request.POST)
            form_error = _bulk_project_error(form_rows)
            if form_error:
                open_modal = True
            else:
                created = 0
                try:
                    with transaction.atomic():
                        for row in form_rows:
                            if not (row["project_no"] or row["project_name"]):
                                continue
                            ProjectReference.objects.create(**row)
                            created += 1
                except IntegrityError:
                    form_error = "项目号已存在，请修改后重试。"
                    open_modal = True
                else:
                    messages.success(request, f"已新增 {created} 个项目。")
                    return redirect("travel:projects")
            form_rows.append({"project_no": "", "project_name": ""})
        elif action == "remove":
            project = get_object_or_404(ProjectReference, pk=request.POST.get("project_id"))
            label = f"{project.project_no} {project.project_name}"
            project.delete()
            messages.success(request, f"已删除项目：{label}。")
            return redirect("travel:projects")
        else:
            messages.error(request, "未知操作。")
    return render(
        request,
        "travel/projects.html",
        {
            "title": "项目管理",
            "subtitle": "维护项目号与项目名称对照，出差审批表填写项目时按此联动带出。",
            "projects": ProjectReference.objects.all(),
            "project_nos": list(
                ProjectReference.objects.values_list("project_no", flat=True).distinct()
            ),
            "form_rows": form_rows,
            "form_error": form_error,
            "open_modal": open_modal,
        },
    )


def _approval_text(items) -> str:
    """把审批记录拼成单行文本，导出与详情页共用同一口径。"""
    lines = []
    for item in items:
        verdict = "通过" if item.approved else "驳回"
        stamp = timezone.localtime(item.created_at).strftime("%Y-%m-%d %H:%M")
        comment = f"：{item.comment}" if item.comment else ""
        lines.append(f"{stamp} {item.actor} {verdict}{comment}")
    return "；".join(lines)


def _check_text(items) -> str:
    lines = []
    for task in items:
        stamp = timezone.localtime(task.created_at).strftime("%Y-%m-%d %H:%M")
        note = f"：{task.note}" if task.note else ""
        lines.append(f"{stamp} {task.checker} {task.get_status_display()}{note}")
    return "；".join(lines)


def _management_workbook(requests, reports):
    """生成单据管理导出工作簿：申请审批表与出差报告两张工作表。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    workbook = Workbook()
    workbook.remove(workbook.active)
    bold = Font(bold=True)
    centered = Alignment(horizontal="center")

    def _sheet(title, headers, widths, rows):
        sheet = workbook.create_sheet(title)
        for index, width in enumerate(widths, start=1):
            sheet.column_dimensions[chr(64 + index)].width = width
        for index, header in enumerate(headers, start=1):
            cell = sheet.cell(row=1, column=index, value=header)
            cell.font = bold
            cell.alignment = centered
        for row_index, values in enumerate(rows, start=2):
            for column, value in enumerate(values, start=1):
                sheet.cell(row=row_index, column=column, value=value)
        sheet.freeze_panes = "A2"
        return sheet

    request_rows = []
    for req in requests:
        request_rows.append(
            [
                req.request_no or "（草稿）",
                str(req.initiator),
                req.cost_department.name,
                req.travel_type.name,
                req.project_name,
                req.project_no,
                req.starts_on,
                req.ends_on,
                req.get_status_display(),
                timezone.localtime(req.submitted_at).strftime("%Y-%m-%d %H:%M")
                if req.submitted_at
                else "",
                _approval_text(req.costapproval_set.all()),
                _approval_text(req.approval_logs.all()),
                _check_text(req.check_tasks.all()),
            ]
        )
    _sheet(
        "出差申请审批表",
        [
            "申请单号",
            "牵头人",
            "费用承担部门",
            "出差类型",
            "项目名称",
            "项目号",
            "出差开始",
            "出差结束",
            "状态",
            "提交时间",
            "费用审核",
            "派差审批",
            "查验",
        ],
        [18, 12, 18, 16, 28, 14, 12, 12, 12, 18, 36, 36, 28],
        request_rows,
    )

    report_rows = []
    for report in reports:
        decisions = "；".join(
            f"{timezone.localtime(item['created_at']):%Y-%m-%d %H:%M} "
            f"{item['leader']} {'通过' if item['approved'] else '驳回'}"
            f"{'：' + item['comment'] if item['comment'] else ''}"
            for item in report["decisions"]
        )
        report_rows.append(
            [
                report["request_no"] or "（草稿）",
                report["name"],
                report["employee_code"],
                report["department"],
                report["travel_type"],
                report["project_name"],
                report["project_no"],
                report["starts_on"],
                report["ends_on"],
                report["status_label"],
                timezone.localtime(report["submitted_at"]).strftime("%Y-%m-%d %H:%M")
                if report["submitted_at"]
                else "",
                report["signed_by"],
                timezone.localtime(report["signed_at"]).strftime("%Y-%m-%d %H:%M")
                if report["signed_at"]
                else "",
                decisions,
                report["content"]["matters"],
            ]
        )
    _sheet(
        "出差报告",
        [
            "申请单号",
            "报告人",
            "工号",
            "出差人员部门",
            "出差类型",
            "项目名称",
            "项目号",
            "出差开始",
            "出差结束",
            "报告状态",
            "提交时间",
            "签署人",
            "签署时间",
            "签署审批意见",
            "报告事项",
        ],
        [18, 12, 14, 18, 16, 28, 14, 12, 12, 14, 18, 12, 18, 40, 50],
        report_rows,
    )
    return workbook


@login_required
def management_export(request):
    """按当前筛选条件导出申请审批表与出差报告 Excel。"""
    _management_guard(request.user)
    filters = _management_filters(request)
    workbook = _management_workbook(management_requests(filters), management_report_rows(filters))
    response = HttpResponse(content_type=XLSX_CONTENT_TYPE)
    filename = quote(f"出差单据管理-{timezone.localdate():%Y%m%d}.xlsx")
    response["Content-Disposition"] = f"attachment; filename*=UTF-8''{filename}"
    workbook.save(response)
    return response


@login_required
@require_POST
def check_done(request, pk):
    from .models import CheckTaskStatus

    task = get_object_or_404(CheckTask, pk=pk, checker=request.user)
    if (
        not request.user.is_active
        or task.request.status not in {Status.PENDING_COST_APPROVAL, Status.PENDING_APPROVAL}
        or Relation.CHECKER not in relations_of(request.user, task.request)
    ):
        raise PermissionDenied
    # 费用审批模式下查验不会产生费用审批决定，避免审核员误点导致单据停在此处。
    if (
        task.request.status == Status.PENDING_COST_APPROVAL
        and task.request.workflow_version
        and task.request.workflow_version.mode == WorkflowMode.APPROVAL
    ):
        messages.error(request, "费用审批模式下请使用「费用审核同意/驳回」，查验不会推进流程。")
        return _station_redirect(request, pk=task.request_id, fallback="travel:check")
    form = CheckResultForm(request.POST)
    if form.is_valid():
        task.status = (
            CheckTaskStatus.DONE
            if form.cleaned_data.get("action") == "confirm"
            else CheckTaskStatus.DISMISSED
        )
        task.note = form.cleaned_data.get("note", "")
        task.save()
        messages.success(request, "查验完成。")
    return _station_redirect(request, pk=task.request_id, fallback="travel:check")

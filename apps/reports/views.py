from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.core.api import AlreadyHandled, BusinessRuleError, Section, TravelRequest, sections_for

from .forms import DecisionForm, ReportForm
from .models import Report, ReportStatus
from .selectors import own_reports, report_data, signing_reports
from .services import activate, evaluate_and_sign, reject_report, submit_report, withdraw_report


def pagination_data(page):
    return {
        "number": page.number,
        "pages": page.paginator.num_pages,
        "previous": page.previous_page_number() if page.has_previous() else None,
        "next": page.next_page_number() if page.has_next() else None,
    }


@login_required
def mine(request):
    rows = own_reports(request.user).order_by("-created_at")
    page = Paginator(rows, 30).get_page(request.GET.get("page"))
    return render(
        request,
        "reports/list.html",
        {
            "title": "我的出差与报告",
            "pagination": pagination_data(page),
            "reports": [report_data(report) for report in page],
        },
    )


@login_required
def pending(request):
    if not request.user.is_active or not request.user.led_departments.exists():
        raise PermissionDenied
    page = Paginator(signing_reports(request.user).order_by("created_at"), 30).get_page(
        request.GET.get("page")
    )
    return render(
        request,
        "reports/list.html",
        {
            "title": "待我签署",
            "pagination": pagination_data(page),
            "reports": [report_data(report) for report in page],
        },
    )


@login_required
def detail(request, pk):
    # 先加载关系元数据判断 section，不在无权限时查询报告正文。
    metadata = get_object_or_404(
        Report.objects.only("id", "request_id", "traveler_id", "status"), pk=pk
    )
    req = metadata.request
    sections = sections_for(request.user, req)
    own = (
        Section.REPORT_OWN in sections
        and req.travelers.filter(pk=metadata.traveler_id, user=request.user).exists()
    )
    if not own and Section.REPORT_CONTENT not in sections:
        raise PermissionDenied
    report = (
        Report.objects.select_related("request__travel_type", "traveler__user__department")
        .prefetch_related("decisions")
        .get(pk=pk)
    )
    can_edit = own and report.status in {ReportStatus.EDITING, ReportStatus.REVISION}
    can_sign = signing_reports(request.user).filter(pk=pk).exists()
    report_form = ReportForm(
        request.POST if request.method == "POST" and own else None,
        initial={**report.content, "eas_amount": report.eas_amount},
    )
    decision_form = DecisionForm(request.POST if request.method == "POST" and not own else None)
    if request.method == "POST":
        try:
            if own:
                if not can_edit:
                    raise PermissionDenied
                if report_form.is_valid():
                    save_draft = request.POST.get("action") == "save"
                    submit_report(
                        report, request.user, report_form.cleaned_data, submit=not save_draft
                    )
                    messages.success(request, "草稿已保存。" if save_draft else "报告已提交。")
                    return redirect("reports:detail", pk=pk)
            elif can_sign:
                if decision_form.is_valid():
                    values = decision_form.cleaned_data
                    if values["action"] == "sign":
                        evaluate_and_sign(
                            report, request.user, values["comment"], values["effect_assessment"]
                        )
                    else:
                        reject_report(report, request.user, values["comment"])
                    messages.success(request, "报告已处理。")
                    return redirect("reports:detail", pk=pk)
            else:
                raise PermissionDenied
        except BusinessRuleError as exc:
            messages.error(request, str(exc))
    return render(
        request,
        "reports/detail.html",
        {
            "report": report_data(report, with_events=True),
            "can_edit": can_edit,
            "can_withdraw": own and report.status == ReportStatus.SUBMITTED,
            "can_sign": can_sign and not own,
            "report_form": report_form if can_edit else None,
            "decision_form": decision_form if can_sign and not own else None,
        },
    )


@login_required
@require_POST
def withdraw(request, pk):
    report = get_object_or_404(Report, pk=pk)
    try:
        withdraw_report(report, request.user)
        messages.success(request, "报告已撤回，可修改后重新提交。")
    except (BusinessRuleError, AlreadyHandled) as exc:
        messages.error(request, str(exc))
    return redirect("reports:detail", pk=pk)


@login_required
@require_POST
def activate_request(request, pk):
    req = get_object_or_404(TravelRequest, pk=pk)
    if not request.user.is_active or request.user.pk != req.initiator_id:
        raise PermissionDenied
    try:
        activate(req)
        messages.success(request, "报告已激活。")
    except BusinessRuleError as exc:
        messages.error(request, str(exc))
    return redirect("core:home")

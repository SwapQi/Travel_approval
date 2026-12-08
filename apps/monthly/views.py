"""财务分析：部门出差情况与出差类型情况统计页及 Excel 导出。"""

from urllib.parse import quote

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import render

from apps.monthly.services import (
    EXPORT_BLOCKS,
    can_view_finance,
    finance_stats,
    finance_workbook,
    parse_month,
    rejection_stats,
    report_completion_stats,
)

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _guard(user) -> None:
    if not can_view_finance(user):
        raise PermissionDenied


def _month_of(request):
    return parse_month(request.GET.get("month"))


@login_required
def dashboard(request):
    """按申请提交月份展示部门出差与出差类型统计，并附全量报告完成与管控成效。"""
    _guard(request.user)
    stats = finance_stats(_month_of(request))
    return render(
        request,
        "monthly/dashboard.html",
        {
            "stats": stats,
            "report_stats": report_completion_stats(),
            "rejection": rejection_stats(),
        },
    )


@login_required
def finance_export(request):
    """导出与图表同数据的 Excel；block 参数可只导出单个维度。"""
    _guard(request.user)
    block = request.GET.get("block")
    workbook, month = finance_workbook(
        _month_of(request), block if block in EXPORT_BLOCKS else None
    )
    response = HttpResponse(content_type=XLSX_CONTENT_TYPE)
    filename = quote(f"财务分析-{month:%Y-%m}.xlsx")
    response["Content-Disposition"] = f"attachment; filename*=UTF-8''{filename}"
    workbook.save(response)
    return response

"""清理测试数据：出差申请单、出差报告、费用池占用金额；账号、组织与费用标准保留。

用法（在仓库根目录）：
    set -a && source .env && set +a && \
    env -u LD_LIBRARY_PATH -u LD_PRELOAD .venv/bin/python scripts/reset_test_data.py --confirm CLEAR

追加 --reset-passwords 会把所有账号密码重置为工号。不加 --confirm CLEAR 时只统计数量，不会删除。
费用池仅清零已报销和在途占用，保留各部门已配置的总预算与预警阈值。
"""

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.db import connection, transaction  # noqa: E402

from apps.budget.models import BudgetPool  # noqa: E402
from apps.core.models import (  # noqa: E402
    CostApproval,
    Notification,
    ProcessLog,
    TravelRequest,
    User,
)
from apps.reports.models import Report, ReportDecision, ReportEvent  # noqa: E402
from apps.travel.models import ApprovalLog, CheckTask  # noqa: E402


def target_rows():
    """按外键依赖顺序返回待删除数据，先删子表，避免 PROTECT 阻止。"""
    return [
        ("出差报告-领导意见", ReportDecision.objects.all()),
        ("出差报告-流程节点", ReportEvent.objects.all()),
        ("出差报告", Report.objects.all()),
        ("费用审核记录", CostApproval.objects.all()),
        ("派差审批记录", ApprovalLog.objects.all()),
        ("流程日志", ProcessLog.objects.all()),
        ("消息通知", Notification.objects.all()),
        ("查验任务", CheckTask.objects.all()),
        ("出差申请单", TravelRequest.objects.all()),
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="清理测试阶段的出差申请、出差报告与费用占用。")
    parser.add_argument("--confirm", help="必须为 CLEAR 才会真正删除")
    parser.add_argument("--reset-passwords", action="store_true", help="把所有账号密码重置为工号")
    args = parser.parse_args()

    with connection.cursor() as cursor:
        cursor.execute("select current_database(), current_schema()")
        database, schema = cursor.fetchone()
    print(f"目标库：{database}，schema：{schema}")

    rows = target_rows()
    for label, queryset in rows:
        print(f"{label}：{queryset.count()} 条")
    print(f"费用池：{BudgetPool.objects.count()} 个（已报销/在途将清零，保留总预算）")
    if args.reset_passwords:
        print(f"密码重置：{User.objects.count()} 个账号将重置为工号")

    if args.confirm != "CLEAR":
        print("未删除任何数据。确认清理请追加 --confirm CLEAR。")
        return 1

    with transaction.atomic():
        for label, queryset in rows:
            deleted, _ = queryset.delete()
            print(f"已删除 {label}：{deleted} 条")
        pools = BudgetPool.objects.update(spent_amount=0, reserved_amount=0)
        print(f"费用池占用已清零：{pools} 个")
        if args.reset_passwords:
            total = 0
            for user in User.objects.all():
                user.set_password(user.username)
                user.must_change_password = False
                user.save(update_fields=["password", "must_change_password"])
                total += 1
            print(f"密码已重置为工号：{total} 个账号")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

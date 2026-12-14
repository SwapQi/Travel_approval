"""一次性校准预算口径：写入费用标准/主要城市、重置 EAS 金额、结算存量单据。

按以下顺序执行，结果幂等（可重复运行，但 EAS 金额每次都会按新随机值重算）：
1. 用 ``apps.budget.seed.STANDARDS`` 覆盖费用标准（此前全为 0.00）；
2. 用 ``apps.budget.seed.MAJOR_CITIES`` 补齐主要城市（含成都）；
3. 所有有效报告的 EAS 差旅金额重置为「审批表预算 ± 300 元」区间随机值；
4. 已闭环单据按报告 EAS 金额结算：释放在途预占、计入已报销；
5. 按单据现状重算四个部门费用池的在途预占与已报销，消除历史漂移。

用法（仓库根目录）：

    set -a && source .env && set +a && \
    env -u LD_LIBRARY_PATH -u LD_PRELOAD .venv/bin/python scripts/sync_budget_baseline.py --confirm APPLY
"""

import argparse
import os
import random
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.db import transaction  # noqa: E402

from apps.budget.api import estimate, settle  # noqa: E402
from apps.budget.models import BudgetPool, TravelStandard  # noqa: E402
from apps.budget.seed import MAJOR_CITIES, STANDARDS  # noqa: E402
from apps.core.api import Status  # noqa: E402
from apps.core.models import City, TravelRequest  # noqa: E402
from apps.reports.api import eas_total_of  # noqa: E402
from apps.reports.models import Report, ReportStatus  # noqa: E402

RANDOM_SEED = 20261205
FLOAT_RANGE = Decimal("300.00")


def sync_standards() -> int:
    """按 seed 中的六档标准覆盖费用标准，返回写入行数。"""
    count = 0
    for (level, category), (daily, long_stay) in STANDARDS.items():
        TravelStandard.objects.update_or_create(
            level=level,
            city_category=category,
            defaults={"daily_rate": daily, "long_stay_rate": long_stay},
        )
        count += 1
    return count


def sync_major_cities() -> int:
    """把 seed 中的主要城市标记到 City.is_major，返回新增标记行数。"""
    marked_total = 0
    for name in MAJOR_CITIES:
        city, _ = City.objects.get_or_create(name=name)
        if not city.is_major:
            city.is_major = True
            city.save(update_fields=["is_major"])
            marked_total += 1
    return marked_total


def per_traveler_base(req: TravelRequest) -> Decimal:
    """单人审批表预算：整单预估按在册出差人数均摊，用于生成每人 EAS 金额。"""
    count = req.travelers.filter(removed_at__isnull=True).count()
    if count <= 0:
        return estimate(req)
    return (estimate(req) / Decimal(count)).quantize(Decimal("0.01"))


def reset_eas_amounts(rng: random.Random) -> int:
    """把所有有效报告的 EAS 金额重置为审批表预算上下浮动 300 元。"""
    changed = 0
    for report in Report.objects.exclude(status=ReportStatus.VOID).select_related("request"):
        base = per_traveler_base(report.request)
        offset = Decimal(str(rng.uniform(-float(FLOAT_RANGE), float(FLOAT_RANGE)))).quantize(
            Decimal("0.01")
        )
        amount = max(Decimal("0.01"), (base + offset).quantize(Decimal("0.01")))
        Report.objects.filter(pk=report.pk).update(eas_amount=amount)
        changed += 1
    return changed


def settle_closed() -> int:
    """已闭环但仍在途占用的单据走闭环结算，释放预占并按 EAS 计入已报销。"""
    count = 0
    for req in TravelRequest.objects.filter(status=Status.CLOSED, reserved_estimate__isnull=False):
        settle(req)
        count += 1
    return count


def rebuild_pools() -> int:
    """按单据现状重算费用池：在途预占=未结算预占合计，已报销=闭环单据 EAS 合计。"""
    reserved: dict[int, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for req in TravelRequest.objects.filter(reserved_estimate__isnull=False):
        reserved[req.cost_department_id] += req.reserved_estimate
    spent: dict[int, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for req in TravelRequest.objects.filter(status=Status.CLOSED):
        spent[req.cost_department_id] += eas_total_of(req)
    count = 0
    for pool in BudgetPool.objects.all():
        BudgetPool.objects.filter(pk=pool.pk).update(
            reserved_amount=reserved[pool.department_id].quantize(Decimal("0.01")),
            spent_amount=spent[pool.department_id].quantize(Decimal("0.01")),
        )
        count += 1
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description="校准费用标准、EAS 金额、在途预占与已报销。")
    parser.add_argument("--confirm", help="必须为 APPLY 才会写入数据库")
    args = parser.parse_args()

    if args.confirm != "APPLY":
        print("预览：将写入费用标准、补齐主要城市、重置全部 EAS 金额并结算已闭环单据。")
        print("确认执行请追加 --confirm APPLY。")
        return 1

    rng = random.Random(RANDOM_SEED)
    with transaction.atomic():
        standards = sync_standards()
        cities = sync_major_cities()
        reports = reset_eas_amounts(rng)
        settled = settle_closed()
        pools = rebuild_pools()

    print(f"费用标准已写入：{standards} 档")
    print(f"主要城市新增：{cities} 个")
    print(f"EAS 差旅金额已重置：{reports} 份报告")
    print(f"已闭环结算：{settled} 张单据")
    print(f"费用池已重算：{pools} 个")
    for pool in BudgetPool.objects.select_related("department").order_by("department__code"):
        print(
            f"  {pool.department.name}：已报销 {pool.spent_amount}，在途预占 {pool.reserved_amount}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""演示数据：budget 模块的部门费用池、城市标准与主要城市名单。"""

from decimal import Decimal

from .models import BudgetPool, CityCategory, TravelStandard

# 主要城市：直辖市、计划单列市与各省（自治区）省会；匹配时忽略末尾「市」。
MAJOR_CITIES = [
    "北京",
    "上海",
    "天津",
    "重庆",
    "广州",
    "深圳",
    "厦门",
    "青岛",
    "大连",
    "宁波",
    "石家庄",
    "太原",
    "呼和浩特",
    "沈阳",
    "长春",
    "哈尔滨",
    "南京",
    "杭州",
    "合肥",
    "福州",
    "南昌",
    "济南",
    "郑州",
    "武汉",
    "长沙",
    "南宁",
    "海口",
    "成都",
    "贵阳",
    "昆明",
    "拉萨",
    "西安",
    "兰州",
    "西宁",
    "银川",
    "乌鲁木齐",
]

# (级别, 城市类别) -> (日标准, 长差日标准)
STANDARDS = {
    ("A", CityCategory.MAJOR): (Decimal("550.00"), Decimal("140.00")),
    ("A", CityCategory.OTHER): (Decimal("450.00"), Decimal("120.00")),
    ("B", CityCategory.MAJOR): (Decimal("450.00"), Decimal("140.00")),
    ("B", CityCategory.OTHER): (Decimal("400.00"), Decimal("120.00")),
    ("C", CityCategory.MAJOR): (Decimal("300.00"), Decimal("140.00")),
    ("C", CityCategory.OTHER): (Decimal("250.00"), Decimal("120.00")),
}

# 演示部门池的预算、已报销与预警线。
POOLS = {
    "DEMO-DEPT": (Decimal("500000.00"), Decimal("80000.00"), Decimal("20.00"), Decimal("30000.00")),
    "DEMO-COST-DEPT": (
        Decimal("800000.00"),
        Decimal("120000.00"),
        Decimal("20.00"),
        Decimal("50000.00"),
    ),
}


def seed_demo(users: dict) -> None:
    from apps.core.api import City, Department

    for code, (total, spent, percent, amount) in POOLS.items():
        department = Department.objects.filter(code=code).first()
        if department is None:
            continue
        BudgetPool.objects.get_or_create(
            department=department,
            defaults={
                "total_budget": total,
                "spent_amount": spent,
                "threshold_percent": percent,
                "threshold_amount": amount,
            },
        )

    for (level, category), (daily, long_stay) in STANDARDS.items():
        TravelStandard.objects.get_or_create(
            level=level,
            city_category=category,
            defaults={"daily_rate": daily, "long_stay_rate": long_stay},
        )

    for name in MAJOR_CITIES:
        City.objects.update_or_create(name=name, defaults={"is_major": True})

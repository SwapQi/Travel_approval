# 为四个预算统计部门建立费用池，并补齐 6 条费用标准占位行。

from django.db import migrations


LEVELS = ("A", "B", "C")
CATEGORIES = ("MAJOR", "OTHER")


def create_scope_rows(apps, schema_editor):
    Department = apps.get_model("core", "Department")
    BudgetPool = apps.get_model("budget", "BudgetPool")
    TravelStandard = apps.get_model("budget", "TravelStandard")
    for department in Department.objects.filter(budget_scope=True):
        BudgetPool.objects.get_or_create(department=department)
    for level in LEVELS:
        for category in CATEGORIES:
            TravelStandard.objects.get_or_create(
                level=level,
                city_category=category,
                defaults={"daily_rate": 0, "long_stay_rate": 0},
            )


class Migration(migrations.Migration):

    dependencies = [
        ("budget", "0001_initial"),
        ("core", "0009_department_budget_scope"),
    ]

    operations = [
        migrations.RunPython(create_scope_rows, migrations.RunPython.noop),
    ]

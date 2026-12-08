# 预算与财务统计收敛到四个真实二级部门，并修正出差类型的费用承担部门。

from django.db import migrations, models

# 纳入预算统计的四个二级部门（按名称匹配真实库）。
BUDGET_DEPARTMENT_NAMES = ("维保技术中心", "工艺质量部", "项目管理部", "经营管理部")

# 出差类型 → 费用承担部门名称（按建议映射）。
TRAVEL_TYPE_COST_DEPARTMENT = {
    "MAINT_SERVICE": "项目管理部",
    "RND_TECH": "维保技术中心",
    "SCI_PROJECT": "维保技术中心",
    "PROCESS_MFG": "工艺质量部",
    "BIZ_MGMT": "经营管理部",
}


def mark_departments(apps, schema_editor):
    Department = apps.get_model("core", "Department")
    Department.objects.filter(name__in=BUDGET_DEPARTMENT_NAMES).update(budget_scope=True)


def unmark_departments(apps, schema_editor):
    Department = apps.get_model("core", "Department")
    Department.objects.update(budget_scope=False)


def map_travel_types(apps, schema_editor):
    Department = apps.get_model("core", "Department")
    TravelType = apps.get_model("core", "TravelType")
    names = set(TRAVEL_TYPE_COST_DEPARTMENT.values())
    departments = {name: Department.objects.filter(name=name).first() for name in names}
    for code, name in TRAVEL_TYPE_COST_DEPARTMENT.items():
        department = departments.get(name)
        if department is None:
            continue
        TravelType.objects.filter(code=code).update(cost_department=department)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0008_alter_user_managers"),
    ]

    operations = [
        migrations.AddField(
            model_name="department",
            name="budget_scope",
            field=models.BooleanField(default=False, verbose_name="纳入预算统计"),
        ),
        migrations.RunPython(mark_departments, unmark_departments),
        migrations.RunPython(map_travel_types, migrations.RunPython.noop),
    ]

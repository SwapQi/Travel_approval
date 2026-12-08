# 新增餐补标准（单人单日固定金额），并预置一行默认值。

from decimal import Decimal

from django.db import migrations, models


DEFAULT_MEAL = Decimal("120.00")


def seed_meal_allowance(apps, schema_editor):
    MealAllowance = apps.get_model("budget", "MealAllowance")
    MealAllowance.objects.get_or_create(pk=1, defaults={"daily_amount": DEFAULT_MEAL})


class Migration(migrations.Migration):

    dependencies = [
        ("budget", "0002_scope_pools"),
    ]

    operations = [
        migrations.CreateModel(
            name="MealAllowance",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "daily_amount",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("0.00"),
                        max_digits=10,
                        verbose_name="餐补（元/人/天）",
                    ),
                ),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "餐补标准",
                "verbose_name_plural": "餐补标准",
            },
        ),
        migrations.AlterField(
            model_name="budgetaudit",
            name="action",
            field=models.CharField(
                choices=[
                    ("POOL_UPDATE", "预算与阈值调整"),
                    ("STANDARD_UPDATE", "费用标准调整"),
                    ("MEAL_UPDATE", "餐补标准调整"),
                    ("CITY_ADD", "新增主要城市"),
                    ("CITY_REMOVE", "删除主要城市"),
                ],
                max_length=30,
            ),
        ),
        migrations.RunPython(seed_meal_allowance, migrations.RunPython.noop),
    ]

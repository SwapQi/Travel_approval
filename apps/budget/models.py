"""预算域模型：费用标准、主要城市、部门费用池与操作留痕。"""

from decimal import Decimal

from django.db import models

from apps.core.api import TravelLevel


class CityCategory(models.TextChoices):
    MAJOR = "MAJOR", "主要城市"
    OTHER = "OTHER", "其他城市"


class MajorCity(models.Model):
    """主要城市名单；匹配时忽略末尾「市」。"""

    name = models.CharField(max_length=60, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "主要城市"
        verbose_name_plural = "主要城市"

    def __str__(self):
        return self.name


class TravelStandard(models.Model):
    """按级别与城市类别维护的日差旅标准；长差标准用于超过 30 天的部分。"""

    level = models.CharField(max_length=1, choices=TravelLevel.choices)
    city_category = models.CharField(max_length=10, choices=CityCategory.choices)
    daily_rate = models.DecimalField("日标准", max_digits=10, decimal_places=2)
    long_stay_rate = models.DecimalField("长差日标准", max_digits=10, decimal_places=2)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["level", "city_category"]
        constraints = [
            models.UniqueConstraint(
                fields=["level", "city_category"], name="unique_standard_level_category"
            )
        ]
        verbose_name = "城市费用标准"
        verbose_name_plural = "城市费用标准"

    def __str__(self):
        return f"{self.get_level_display()} · {self.get_city_category_display()}"


class MealAllowance(models.Model):
    """差旅餐补标准：每人每日固定金额，仅维护一行，由后台调整。"""

    daily_amount = models.DecimalField(
        "餐补（元/人/天）", max_digits=10, decimal_places=2, default=Decimal("0.00")
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "餐补标准"
        verbose_name_plural = "餐补标准"

    def __str__(self):
        return f"餐补 {self.daily_amount}/人/天"


class BudgetPool(models.Model):
    """每个费用承担部门一个费用池；可用 = 总预算 − 已报销 − 在途预占。"""

    department = models.OneToOneField(
        "core.Department", on_delete=models.PROTECT, related_name="budget_pool"
    )
    total_budget = models.DecimalField(
        "总预算", max_digits=14, decimal_places=2, default=Decimal("0.00")
    )
    spent_amount = models.DecimalField(
        "已报销", max_digits=14, decimal_places=2, default=Decimal("0.00")
    )
    reserved_amount = models.DecimalField(
        "在途预占", max_digits=14, decimal_places=2, default=Decimal("0.00")
    )
    threshold_percent = models.DecimalField(
        "预警线（百分比）", max_digits=5, decimal_places=2, default=Decimal("20.00")
    )
    threshold_amount = models.DecimalField(
        "预警线（金额）", max_digits=14, decimal_places=2, default=Decimal("10000.00")
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["department__code"]
        verbose_name = "费用池"
        verbose_name_plural = "费用池"

    def __str__(self):
        return self.department.name

    @property
    def available(self) -> Decimal:
        return self.total_budget - self.spent_amount - self.reserved_amount

    @property
    def alert(self) -> str:
        """返回 none / negative / threshold；负余额优先于阈值预警。"""
        if self.available < 0:
            return "negative"
        if self.available < self.threshold_amount:
            return "threshold"
        if self.total_budget > 0 and (
            self.available / self.total_budget * 100 < self.threshold_percent
        ):
            return "threshold"
        return "none"


class BudgetAudit(models.Model):
    """预算后台操作留痕；不由 core 的审计日志承担，避免跨权属写入。"""

    class Action(models.TextChoices):
        POOL_UPDATE = "POOL_UPDATE", "预算与阈值调整"
        STANDARD_UPDATE = "STANDARD_UPDATE", "费用标准调整"
        MEAL_UPDATE = "MEAL_UPDATE", "餐补标准调整"
        CITY_ADD = "CITY_ADD", "新增主要城市"
        CITY_REMOVE = "CITY_REMOVE", "删除主要城市"

    actor = models.ForeignKey("core.User", null=True, on_delete=models.PROTECT)
    action = models.CharField(max_length=30, choices=Action.choices)
    summary = models.CharField(max_length=200)
    detail = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "预算操作记录"
        verbose_name_plural = "预算操作记录"

    def __str__(self):
        return self.summary

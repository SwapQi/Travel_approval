"""预算后台表单：费用池阈值调整与主要城市维护。"""

from django import forms

from .models import BudgetPool, MajorCity


class BudgetPoolForm(forms.ModelForm):
    reason = forms.CharField(
        label="调整原因",
        max_length=200,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="调整预算或预警线必须填写原因，写入操作记录。",
    )

    class Meta:
        model = BudgetPool
        fields = ["total_budget", "threshold_percent", "threshold_amount"]
        labels = {
            "total_budget": "总预算（元）",
            "threshold_percent": "预警线（剩余百分比）",
            "threshold_amount": "预警线（剩余金额，元）",
        }

    def clean_total_budget(self):
        value = self.cleaned_data["total_budget"]
        if value < 0:
            raise forms.ValidationError("总预算不能为负数。")
        return value

    def clean_threshold_percent(self):
        value = self.cleaned_data["threshold_percent"]
        if value < 0 or value > 100:
            raise forms.ValidationError("预警百分比应在 0 到 100 之间。")
        return value

    def clean_threshold_amount(self):
        value = self.cleaned_data["threshold_amount"]
        if value < 0:
            raise forms.ValidationError("预警金额不能为负数。")
        return value


class MajorCityForm(forms.ModelForm):
    class Meta:
        model = MajorCity
        fields = ["name"]
        labels = {"name": "城市名称"}

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if not name:
            raise forms.ValidationError("请填写城市名称。")
        return name

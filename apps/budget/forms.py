"""预算后台表单：费用池阈值调整与主要城市维护。"""

from django import forms

from apps.core.api import City

from .models import BudgetPool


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


class MajorCityForm(forms.Form):
    """从统一城市表中挑选一个城市，打上「主要（一线）城市」标记。"""

    city = forms.ModelChoiceField(
        queryset=City.objects.none(),
        label="新增城市",
        empty_label="搜索并选择城市",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["city"].queryset = City.objects.filter(active=True, is_major=False)

    def clean_city(self):
        city = self.cleaned_data["city"]
        if city is None:
            raise forms.ValidationError("请选择城市。")
        return city

from decimal import Decimal

from django import forms


class ReportForm(forms.Form):
    location = forms.CharField(label="地点", max_length=200)
    eas_reimbursement_no = forms.CharField(
        label="EAS 费用报销单据编号", max_length=100, required=False
    )
    source_unit = forms.CharField(label="任务来源单位", max_length=200, required=False)
    matters = forms.CharField(label="报告事项", max_length=10000, widget=forms.Textarea)
    eas_amount = forms.DecimalField(
        label="EAS差旅金额（元）",
        max_digits=12,
        decimal_places=2,
        # 需求口径：实际出差金额必填、正数、最多两位小数（不允许 0）。
        min_value=Decimal("0.01"),
    )
    # 评价和牵头部门意见只由领导签署，不接受出差人员输入。


class DecisionForm(forms.Form):
    comment = forms.CharField(
        label="评价及签署意见 / 驳回原因", max_length=5000, widget=forms.Textarea
    )
    effect_assessment = forms.CharField(
        label="出差效果评估", required=False, max_length=5000, widget=forms.Textarea
    )
    action = forms.ChoiceField(choices=[("sign", "签署通过"), ("reject", "驳回本人报告")])

from django import forms
from django.contrib.auth.forms import AuthenticationForm

from .enums import TravelLevel, WorkflowMode
from .models import User


class EmployeeLoginForm(AuthenticationForm):
    username = forms.CharField(
        label="工号",
        max_length=150,
        widget=forms.TextInput(
            attrs={"placeholder": "请输入工号", "autocomplete": "username", "autofocus": True}
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password"].widget.attrs.update(
            {"placeholder": "请输入密码", "autocomplete": "current-password"}
        )


class WorkflowForm(forms.Form):
    mode = forms.ChoiceField(label="费用审核流程", choices=WorkflowMode.choices)


class IdentitySwitchForm(forms.Form):
    employee_code = forms.CharField(label="演示账号工号", max_length=150)


class EmployeeForm(forms.ModelForm):
    """超级管理员维护员工账号；密码不在本表单维护，新增时由服务设置。"""

    class Meta:
        model = User
        fields = [
            "username",
            "display_name",
            "position",
            "department",
            "travel_level",
            "eligible_traveler",
            "is_active",
            "roles",
        ]
        labels = {
            "username": "工号（登录账号）",
            "display_name": "姓名",
            "position": "职位",
            "department": "所属部门",
            "travel_level": "出差级别",
            "eligible_traveler": "允许被填报为出差人员",
            "is_active": "账号启用",
            "roles": "固定角色",
        }

    def clean_username(self):
        return self.cleaned_data["username"].strip()


class EmployeeImportForm(forms.Form):
    file = forms.FileField(label="员工数据文件（.xlsx）", allow_empty_file=False)

    def clean_file(self):
        uploaded = self.cleaned_data["file"]
        name = (uploaded.name or "").lower()
        if not name.endswith(".xlsx"):
            raise forms.ValidationError("请上传 .xlsx 格式的员工数据文件。")
        if uploaded.size > 10 * 1024 * 1024:
            raise forms.ValidationError("员工数据文件不能超过 10MB。")
        return uploaded


class TravelLevelForm(forms.Form):
    travel_level = forms.ChoiceField(label="出差级别", choices=TravelLevel.choices)

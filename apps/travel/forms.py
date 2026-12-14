from django import forms
from django.core.exceptions import ValidationError
from django.forms import BaseInlineFormSet, inlineformset_factory
from django.utils.html import format_html

from apps.core.api import City, Itinerary, Traveler, TravelRequest, User, traveler_label

# 申请表单中出差类型的展示名：主名一行，括号说明换行显示；未列出的类型沿用库中名称。
TRAVEL_TYPE_LABELS = {
    "MAINT_SERVICE": ("维保项目", "（维保服务差旅）"),
    "RND_TECH": ("研发部门", "（国内其它出差）"),
    "PROCESS_MFG": ("制造部门", "（一般差旅）"),
    "BIZ_MGMT": ("管理部门", "（一般差旅）"),
}


def _travel_type_label(travel_type):
    """出差类型选项标签，主名与括号说明分两行渲染。

    主名始终包一层 ``.t-travel-type-name``，以保证「科研项目」等无括号说明的类型
    也应用统一的 #00BFFF 字体颜色。
    """
    main, note = TRAVEL_TYPE_LABELS.get(travel_type.code, (travel_type.name, ""))
    if not note:
        return format_html('<span class="t-travel-type-name">{}</span>', main)
    return format_html(
        '<span class="t-travel-type-name">{}</span><span class="t-travel-type-note">{}</span>',
        main,
        note,
    )


class CitySelect(forms.Select):
    """城市下拉仅渲染已选中项，候选由城市搜索接口按需提供。

    全国客运城市数百个，全量渲染到每行行程不可用；校验仍走完整 queryset。
    """

    def optgroups(self, name, value, attrs=None):
        selected = {str(item) for item in value}
        original = self.choices
        self.choices = [choice for choice in original if str(choice[0]) in selected]
        try:
            return super().optgroups(name, value, attrs)
        finally:
            self.choices = original


class CityChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, city):
        return city.name


class RequestForm(forms.ModelForm):
    departure_city = CityChoiceField(
        queryset=City.objects.none(), widget=CitySelect, label="出发城市"
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["travel_type"].queryset = self.fields["travel_type"].queryset.filter(
            active=True,
            code__in=["MAINT_SERVICE", "RND_TECH", "SCI_PROJECT", "BIZ_MGMT", "PROCESS_MFG"],
        )
        self.fields["travel_type"].label_from_instance = _travel_type_label
        for name in ("contact_phone", "project_name", "project_no", "task_source", "objectives"):
            self.fields[name].required = True
        self.fields["travel_type"].empty_label = None
        self.fields["traffic_fee"].required = False
        # 交通费由行程自动计算，前端只读展示。
        self.fields["traffic_fee"].widget.attrs["readonly"] = "readonly"
        self.fields["departure_city"].required = True
        self.fields["departure_city"].queryset = City.objects.filter(active=True)
        self.fields["departure_city"].empty_label = "搜索并选择城市"

    def clean_contact_phone(self):
        phone = self.cleaned_data["contact_phone"].strip()
        if not phone.isdigit() or len(phone) != 11 or not phone.startswith("1"):
            raise ValidationError("请填写 11 位手机号码。")
        return phone

    class Meta:
        model = TravelRequest
        fields = [
            "contact_name",
            "contact_phone",
            "departure_city",
            "travel_type",
            "project_name",
            "project_no",
            "task_source",
            "objectives",
            "traffic_fee",
        ]
        widgets = {
            "travel_type": forms.RadioSelect(),
            "objectives": forms.Textarea(attrs={"rows": 3}),
            "traffic_fee": forms.NumberInput(
                attrs={"min": "0", "step": "0.01", "placeholder": "0.00"}
            ),
        }


class ItineraryForm(forms.ModelForm):
    from_city = CityChoiceField(queryset=City.objects.none(), widget=CitySelect, label="出发城市")
    to_city = CityChoiceField(queryset=City.objects.none(), widget=CitySelect, label="到达城市")
    starts_on = forms.DateField(label="出发日期", widget=forms.DateInput(attrs={"type": "date"}))
    ends_on = forms.DateField(label="离开日期", widget=forms.DateInput(attrs={"type": "date"}))

    class Meta:
        model = Itinerary
        fields = ["from_city", "to_city", "starts_on", "ends_on", "task"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["task"].required = True
        for name in ("from_city", "to_city"):
            self.fields[name].queryset = City.objects.filter(active=True)
            self.fields[name].empty_label = "选择城市"

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("starts_on"), cleaned.get("ends_on")
        if start and end and start > end:
            self.add_error("ends_on", "离开日期不能早于出发日期。")
        return cleaned


class ItineraryFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        rows = []
        for form in self.forms:
            if not form.cleaned_data or form.cleaned_data.get("DELETE"):
                continue
            start, end = form.cleaned_data["starts_on"], form.cleaned_data["ends_on"]
            if start > end:
                form.add_error("ends_on", "离开日期不能早于出发日期。")
            else:
                rows.append(
                    {
                        "start": start,
                        "end": end,
                        "from_city": form.cleaned_data.get("from_city"),
                        "to_city": form.cleaned_data.get("to_city"),
                    }
                )
        if any(form.errors for form in self.forms):
            return
        by_date = sorted(rows, key=lambda row: row["start"])
        if any(
            current["start"] <= previous["end"]
            for previous, current in zip(by_date, by_date[1:], strict=False)
        ):
            raise ValidationError("行程日期不可重叠，请核对各站日期。")
        departure_id = getattr(self.instance, "departure_city_id", None)
        if rows and departure_id and rows[0]["from_city"].pk != departure_id:
            raise ValidationError("首段行程的出发城市必须与单据出发城市一致。")
        for previous, current in zip(rows, rows[1:], strict=False):
            if previous["to_city"].pk != current["from_city"].pk:
                raise ValidationError(
                    f"行程需逐段衔接：{current['from_city'].name} 段应从 "
                    f"{previous['to_city'].name} 出发。"
                )


class TravelerSelect(forms.Select):
    """下拉仅渲染已选中的选项，其余候选由搜索接口按需提供。

    员工库全量渲染在数百人规模不可用，候选人员改由出差人员搜索接口提供；
    校验仍走 ModelChoiceField 的完整 queryset，不受渲染裁剪影响。
    """

    def optgroups(self, name, value, attrs=None):
        selected = {str(item) for item in value}
        original = self.choices
        self.choices = [choice for choice in original if str(choice[0]) in selected]
        try:
            return super().optgroups(name, value, attrs)
        finally:
            self.choices = original


class TravelerChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, user):
        return traveler_label(user)


class TravelerForm(forms.ModelForm):
    user = TravelerChoiceField(
        queryset=User.objects.none(), widget=TravelerSelect, label="出差人员"
    )

    class Meta:
        model = Traveler
        fields = ["user", "assignment"]
        widgets = {"assignment": forms.TextInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = (
            User.objects.filter(is_active=True, eligible_traveler=True, department__in_scope=True)
            .select_related("department")
            .order_by("username")
        )
        self.fields["user"].empty_label = "选择姓名 / 工号 / 部门"
        self.fields["assignment"].required = True

    def _post_clean(self):
        user = self.cleaned_data.get("user")
        if user:
            self.instance.employee_code = user.username
            self.instance.name = user.display_name or user.username
        super()._post_clean()


class TravelerFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        people = [
            form.cleaned_data["user"].pk
            for form in self.forms
            if form.cleaned_data and not form.cleaned_data.get("DELETE")
        ]
        if len(people) != len(set(people)):
            raise ValidationError("同一工号不能在出差人员清单中重复。")


ItineraryForms = inlineformset_factory(
    TravelRequest,
    Itinerary,
    form=ItineraryForm,
    formset=ItineraryFormSet,
    extra=0,
    min_num=1,
    validate_min=True,
    can_delete=True,
)
TravelerForms = inlineformset_factory(
    TravelRequest,
    Traveler,
    form=TravelerForm,
    formset=TravelerFormSet,
    extra=0,
    min_num=1,
    validate_min=True,
    can_delete=True,
)


class CheckResultForm(forms.Form):
    note = forms.CharField(
        label="查验备注", widget=forms.Textarea(attrs={"rows": 3}), required=False
    )
    action = forms.ChoiceField(
        choices=[("confirm", "确认无误"), ("flag", "标记有误")], widget=forms.RadioSelect
    )


class ApprovalForm(forms.Form):
    comment = forms.CharField(
        label="审批意见", widget=forms.Textarea(attrs={"rows": 3}), required=False
    )


class RejectForm(forms.Form):
    reason = forms.CharField(
        label="驳回原因", widget=forms.Textarea(attrs={"rows": 3}), required=True
    )

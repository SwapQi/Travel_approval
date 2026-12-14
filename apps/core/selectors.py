from datetime import date, datetime, time

from django.conf import settings
from django.db.models import Case, Prefetch, Q, QuerySet, Value, When
from django.utils import timezone

from .enums import Relation, RoleCode, Section, Status
from .models import (
    City,
    CostApproval,
    Department,
    Itinerary,
    TravelRequest,
    TravelType,
    User,
    WorkflowConfiguration,
)


def current_workflow_mode() -> str:
    """读取当前费用审核模式，未配置时提示管理员初始化。"""
    from .exceptions import BusinessRuleError

    config = WorkflowConfiguration.objects.select_related("current_version").first()
    if not config:
        raise BusinessRuleError("请超级管理员先配置费用审核流程。")
    return config.current_version.mode


# † 项默认关闭，确认后仅调整此矩阵及设置。
RELATION_SECTIONS = {
    Relation.INITIATOR: {Section.FORM, Section.TIMELINE},
    Relation.TRAVELER: {Section.FORM, Section.TIMELINE, Section.REPORT_OWN},
    Relation.CHECKER: {
        Section.FORM,
        Section.TIMELINE,
        Section.CHECK_RESULT,
        Section.BUDGET_FULL,
        Section.BUDGET_BRIEF,
    },
    Relation.COST_LEADER: {
        Section.FORM,
        Section.TIMELINE,
        Section.CHECK_RESULT,
        Section.REPORT_STATUS,
        Section.REPORT_CONTENT,
    },
}
PROVISIONAL_SECTIONS = {
    Relation.INITIATOR: {Section.ALERT_NOTICE, Section.REPORT_STATUS},
    Relation.COST_LEADER: {Section.BUDGET_BRIEF},
}


def role_codes(user: User) -> set[str]:
    """一次加载当前账号的固定角色编码，同一请求内复用，避免逐次查库。"""
    if not user.is_authenticated or not user.is_active:
        return set()
    codes = getattr(user, "_role_codes_cache", None)
    if codes is None:
        codes = set(user.roles.values_list("code", flat=True))
        user._role_codes_cache = codes
    return codes


def has_role(user: User, code: str) -> bool:
    """判断有效账号是否具有固定角色。"""
    return code in role_codes(user)


def leads_any_department(user: User) -> bool:
    """当前账号是否领导至少一个部门；同一请求内复用结果。"""
    if not user.is_authenticated or not user.is_active:
        return False
    cached = getattr(user, "_leads_department_cache", None)
    if cached is None:
        cached = user.led_departments.exists()
        user._leads_department_cache = cached
    return cached


def checkers_of(travel_type: TravelType) -> set[User]:
    """返回类型对应的有效审核员集合。

    审核员完全按后台为该类型配置的名单派生，不再按固定角色自动并入，
    避免「某类型只设一位审核员」的口径被角色回退绕过。
    """
    return set(travel_type.checkers.filter(is_active=True))


def dept_leaders_of(dept: Department | None) -> set[User]:
    """返回部门有效领导集合，空部门返回空集合。"""
    return set(dept.leaders.filter(is_active=True)) if dept else set()


def cost_leaders_of(cost_dept: Department | None) -> set[User]:
    """返回费用承担部门的有效领导集合。"""
    return dept_leaders_of(cost_dept)


def budget_departments() -> QuerySet[Department]:
    """纳入预算与财务统计的部门（当前为四个真实二级部门）。"""
    return Department.objects.filter(budget_scope=True)


def budget_department_map() -> dict[int, Department]:
    """部门主键 → 其归属的预算统计部门（自身或最近上级）。

    只用两次查询构建整棵部门树的归并结果，子部门自动归并到上级；
    未落在四个统计部门下的部门不出现在结果中。
    """
    nodes = {
        item.pk: item for item in Department.objects.only("id", "name", "parent_id", "budget_scope")
    }
    scoped = {pk: item for pk, item in nodes.items() if item.budget_scope}
    mapping: dict[int, Department] = {}
    for pk in nodes:
        current = nodes[pk]
        seen: set[int] = set()
        while current is not None and current.pk not in seen:
            seen.add(current.pk)
            if current.pk in scoped:
                mapping[pk] = scoped[current.pk]
                break
            current = nodes.get(current.parent_id)
    return mapping


def budget_department_of(department: Department | None) -> Department | None:
    """单个部门的预算统计归属；未纳入统计时返回 None。"""
    if department is None:
        return None
    return budget_department_map().get(department.pk)


def relations_of(user: User, req: TravelRequest) -> set[Relation]:
    """按本单实际关系推导角色，不凭固定角色扩大范围。

    结果按单据主键挂在当前账号上，同一请求内多处调用只查一次库。
    """
    if not user.is_authenticated or not user.is_active:
        return set()
    cache = getattr(user, "_relations_cache", None)
    if cache is None:
        cache = {}
        user._relations_cache = cache
    if req.pk in cache:
        return cache[req.pk]
    relations = set()
    if user.pk == req.initiator_id:
        relations.add(Relation.INITIATOR)
    if req.travelers.filter(
        user=user, employee_code=user.username, removed_at__isnull=True
    ).exists():
        relations.add(Relation.TRAVELER)
    if req.travel_type.checkers.filter(pk=user.pk, is_active=True).exists():
        relations.add(Relation.CHECKER)
    if req.cost_department.leaders.filter(pk=user.pk, is_active=True).exists():
        relations.add(Relation.COST_LEADER)
    cache[req.pk] = relations
    return relations


def sections_for(user: User, req: TravelRequest) -> set[Section]:
    """服务端集中计算 section 权限，未确认项默认拒绝。"""
    if not user.is_authenticated or not user.is_active:
        return set()
    sections = set()
    if user.is_superuser or has_role(user, RoleCode.SYSTEM_ADMIN):
        sections = set(Section) - {Section.REPORT_OWN}
    if settings.ENABLE_PROVISIONAL_VISIBILITY and (
        has_role(user, RoleCode.BUSINESS_ADMIN) or has_role(user, RoleCode.COST_STAFF)
    ):
        sections |= set(Section) - {Section.REPORT_OWN}
    for relation in relations_of(user, req):
        sections |= RELATION_SECTIONS[relation]
        if settings.ENABLE_PROVISIONAL_VISIBILITY:
            sections |= PROVISIONAL_SECTIONS.get(relation, set())
    return sections


def traveler_label(user: User) -> str:
    """出差人员展示标签：姓名 · 工号 · 部门 · 岗位。"""
    department = user.department.name if user.department_id else "未维护部门"
    return (
        f"{user.display_name or user.username} · {user.username} · {department}"
        f" · {user.position or '未维护岗位'}"
    )


def traveler_candidates(query: str, limit: int = 20) -> list[dict]:
    """员工库候选：姓名模糊匹配或工号精确匹配，仅范围内可填报的有效员工。

    工号精确命中排在最前；查询为空时返回默认候选，供点击输入框直接展开。
    """
    keyword = (query or "").strip()
    base = User.objects.filter(
        is_active=True, eligible_traveler=True, department__in_scope=True
    ).select_related("department")
    if keyword:
        queryset = (
            base.filter(Q(display_name__icontains=keyword) | Q(username__iexact=keyword))
            .annotate(
                exact_code=Case(
                    When(username__iexact=keyword, then=Value(1)),
                    default=Value(0),
                )
            )
            .order_by("-exact_code", "username")[:limit]
        )
    else:
        queryset = base.order_by("username")[:limit]
    return [
        {
            "pk": str(user.pk),
            "code": user.username,
            "name": user.display_name or user.username,
            "department": user.department.name if user.department_id else "未维护部门",
            "position": user.position or "未维护岗位",
            "label": traveler_label(user),
        }
        for user in queryset
    ]


def reviewer_candidates(query: str, limit: int = 20) -> list[dict]:
    """审批人候选：全部有效账号，姓名模糊或工号精确匹配，精确命中置顶。

    审批人只要求账号有效，不要求可被填报或落在预算部门范围内，
    因此不能复用 traveler_candidates 的过滤口径。
    """
    keyword = (query or "").strip()
    base = User.objects.filter(is_active=True).select_related("department")
    if keyword:
        queryset = (
            base.filter(Q(display_name__icontains=keyword) | Q(username__iexact=keyword))
            .annotate(
                exact_code=Case(
                    When(username__iexact=keyword, then=Value(1)),
                    default=Value(0),
                )
            )
            .order_by("-exact_code", "username")[:limit]
        )
    else:
        queryset = base.order_by("username")[:limit]
    return [
        {
            "pk": str(user.pk),
            "code": user.username,
            "name": user.display_name or user.username,
            "department": user.department.name if user.department_id else "未维护部门",
            "position": user.position or "未维护岗位",
            "label": traveler_label(user),
        }
        for user in queryset
    ]


def city_candidates(query: str, limit: int = 20) -> list[dict]:
    """城市候选：名称/拼音/简拼模糊匹配，名称前缀命中优先，主要城市其次。

    查询为空时按主要城市优先返回默认候选，供点击输入框直接展开。
    """
    keyword = (query or "").strip()
    base = City.objects.filter(active=True)
    if keyword:
        queryset = (
            base.filter(
                Q(name__icontains=keyword)
                | Q(pinyin__icontains=keyword.lower())
                | Q(py_short__icontains=keyword.lower())
            )
            .annotate(
                exact_name=Case(When(name__istartswith=keyword, then=Value(1)), default=Value(0))
            )
            .order_by("-exact_name", "-is_major", "name")[:limit]
        )
    else:
        queryset = base.order_by("-is_major", "name")[:limit]
    return [
        {
            "pk": str(city.pk),
            "name": city.name,
            "pinyin": city.pinyin,
            "is_major": city.is_major,
            "label": " · ".join(part for part in (city.name, city.pinyin) if part),
        }
        for city in queryset
    ]


def closed_requests(month: date) -> QuerySet[TravelRequest]:
    """按上海时区闭环月份查询单据，月份必须为每月首日。"""
    if not isinstance(month, date) or month.day != 1:
        raise ValueError("月份必须为每月首日的 date。")
    end = date(month.year + 1, 1, 1) if month.month == 12 else date(month.year, month.month + 1, 1)
    # 用带时区的 datetime 区间而非 closed_at__date，保留 (status, closed_at) 索引。
    start_at = timezone.make_aware(datetime.combine(month, time.min))
    end_at = timezone.make_aware(datetime.combine(end, time.min))
    return TravelRequest.objects.filter(
        status=Status.CLOSED, closed_at__gte=start_at, closed_at__lt=end_at
    )


def request_context(req: TravelRequest, user: User) -> dict:
    """仅返回获授权区块的白名单字段，不返回 ORM 对象。"""
    sections = sections_for(user, req)
    result = {}
    if Section.FORM in sections:
        result["form_section"] = {
            "id": str(req.pk),
            "request_no": req.request_no,
            "contact_name": req.contact_name,
            "contact_phone": req.contact_phone,
            "department": req.initiator_department.name,
            "travel_type": req.travel_type.name,
            "starts_on": req.starts_on,
            "ends_on": req.ends_on,
            "departure_city": (req.departure_city.name if req.departure_city_id else None),
            "project_name": req.project_name,
            "project_no": req.project_no,
            "task_source": req.task_source,
            "objectives": req.objectives,
            "plan": req.plan,
            "itineraries": list(
                req.itineraries.values(
                    "starts_on", "ends_on", "from_city__name", "to_city__name", "task"
                )
            ),
            "travelers": list(
                req.travelers.filter(removed_at__isnull=True).values(
                    "name", "employee_code", "assignment"
                )
            ),
        }
    if Section.TIMELINE in sections:
        result["timeline_section"] = {
            "status": req.status,
            "status_label": req.get_status_display(),
            "logs": list(req.logs.values("created_at", "from_status", "to_status", "reason")),
        }
    return result


def cost_approvals_by(user):
    """当前用户已作出的费用审核决定（同意 / 驳回），按时间倒序。"""
    return (
        CostApproval.objects.filter(actor=user)
        .select_related(
            "request",
            "request__initiator",
            "request__travel_type",
            "request__cost_department",
        )
        .prefetch_related(
            Prefetch(
                "request__itineraries",
                queryset=Itinerary.objects.order_by("starts_on"),
            ),
        )
        .order_by("-created_at")
    )

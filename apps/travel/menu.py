"""travel 菜单入口。"""

from apps.core.api import RoleCode, Status, has_role, leads_any_department

from .models import CheckTask, CheckTaskStatus


def _has_pending_check(user) -> bool:
    """轻量判断是否存在待查验任务，不加载单据、行程等关联数据。"""
    return CheckTask.objects.filter(
        checker=user,
        status=CheckTaskStatus.PENDING,
        request__status__in=[Status.PENDING_COST_APPROVAL, Status.PENDING_APPROVAL],
    ).exists()


def menu_items(user) -> list:
    if not user.is_authenticated or not user.is_active:
        return []
    items = [
        {"label": "我的出差审批表", "url_name": "travel:mine", "icon": "clipboard", "order": 10}
    ]
    # 审批台常驻：费用审核员即使暂时没有待办也能进入列表查看；被显式配置到出差类型
    # 审核员名单的账号通过实际的查验任务保留入口。
    if has_role(user, RoleCode.CHECKER) or _has_pending_check(user):
        items.append(
            {
                "label": "审批台（费用审核）",
                "url_name": "travel:check",
                "icon": "search",
                "order": 92,
            }
        )
    # 费用承担部门领导按「所领导部门」或固定角色常驻入口，供随时查看待派差审批列表。
    if has_role(user, RoleCode.COST_LEADER) or leads_any_department(user):
        items.append(
            {
                "label": "审批台（派差审批）",
                "url_name": "travel:approve-list",
                "icon": "check-circle",
                "order": 93,
            }
        )
    # 项目管理仅向超级管理员与财务预算管理员开放，用于维护项目号/项目名称对照。
    if user.is_superuser or has_role(user, RoleCode.COST_STAFF):
        items.append(
            {
                "label": "项目管理",
                "url_name": "travel:projects",
                "icon": "folder",
                "order": 94,
            }
        )
    return items

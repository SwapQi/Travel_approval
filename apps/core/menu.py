from .enums import RoleCode
from .selectors import has_role


def menu_items(user) -> list:
    """提供 core 自有入口，不手写其他模块菜单。"""
    if not user.is_authenticated or not user.is_active:
        return []
    items = [
        {"label": "工作台", "url_name": "core:home", "icon": "house", "order": 0},
        {"label": "我的账号", "url_name": "core:profile", "icon": "user", "order": 30},
    ]
    if user.is_superuser:
        items.append(
            {"label": "流程配置", "url_name": "core:workflow", "icon": "settings", "order": 90}
        )
    if user.is_superuser or has_role(user, RoleCode.COST_STAFF):
        items.append(
            {"label": "事业部总览", "url_name": "core:overview", "icon": "chart", "order": 96}
        )
        items.append(
            {"label": "单据管理", "url_name": "travel:management", "icon": "file-text", "order": 97}
        )
    if user.is_superuser or has_role(user, RoleCode.SYSTEM_ADMIN):
        items.append(
            {"label": "账号与角色", "url_name": "core:accounts", "icon": "users", "order": 100}
        )
        items.append(
            {"label": "审批人配置", "url_name": "core:reviewers", "icon": "users", "order": 104}
        )
        items.append(
            {"label": "操作日志", "url_name": "core:audit-logs", "icon": "file-text", "order": 103}
        )
    if user.is_superuser:
        items.append(
            {"label": "员工管理", "url_name": "core:employee-list", "icon": "users", "order": 101}
        )
    if user.is_superuser or has_role(user, RoleCode.COST_STAFF):
        items.append(
            {"label": "出差级别", "url_name": "core:travel-levels", "icon": "users", "order": 102}
        )
    return items

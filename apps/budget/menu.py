from apps.core.api import RoleCode, has_role


def menu_items(user) -> list:
    if not user.is_authenticated or not user.is_active:
        return []
    if not (
        user.is_superuser
        or has_role(user, RoleCode.SYSTEM_ADMIN)
        or has_role(user, RoleCode.COST_STAFF)
    ):
        return []
    return [
        {
            "label": "预算管理",
            "url_name": "budget:index",
            "icon": "wallet",
            "order": 91,
        }
    ]

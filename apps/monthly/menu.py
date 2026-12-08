from apps.monthly.services import can_view_finance


def menu_items(user) -> list:
    """向管理类角色（业务管理员、成本人员、系统管理员）提供财务分析入口。"""
    if not can_view_finance(user):
        return []
    return [
        {
            "label": "财务分析",
            "url_name": "monthly:dashboard",
            "icon": "chart",
            "order": 95,
        }
    ]

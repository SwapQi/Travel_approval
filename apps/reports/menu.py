from apps.core.api import leads_any_department


def menu_items(user) -> list:
    """提供本人报告入口及本部门领导签署入口。"""
    if not user.is_authenticated or not user.is_active:
        return []
    items = [
        {"label": "我的出差报告", "url_name": "reports:mine", "icon": "file-text", "order": 20}
    ]
    if leads_any_department(user):
        items.append(
            {"label": "待我签署", "url_name": "reports:pending", "icon": "pen-line", "order": 94}
        )
    return items

from importlib import import_module
from importlib.util import find_spec

from django.conf import settings
from django.urls import NoReverseMatch, reverse

# 进程启动后各 app 是否提供 menu 模块不会变化，探测结果缓存到模块级，避免每请求做文件系统查找。
_MENU_MODULES: dict[str, str] = {}


def _menu_module(app: str) -> str:
    module = f"apps.{app}.menu"
    if app not in _MENU_MODULES:
        _MENU_MODULES[app] = module if find_spec(module) else ""
    return _MENU_MODULES[app]


def navigation(request) -> dict:
    """汇总各 app 菜单和站内未读数，不附带单据数据。"""
    if not request.user.is_authenticated or not request.user.is_active:
        return {"navigation": [], "has_management_navigation": False, "unread_count": 0}
    items = []
    for app in settings.APP_NAMES:
        module = _menu_module(app)
        if not module:
            continue
        for item in import_module(module).menu_items(request.user):
            try:
                items.append({**item, "url": reverse(item["url_name"])})
            except NoReverseMatch:
                continue
    navigation = sorted(items, key=lambda item: item["order"])
    return {
        "navigation": navigation,
        "has_management_navigation": any(item["order"] >= 90 for item in navigation),
        "unread_count": request.user.notifications.filter(read_at__isnull=True).count(),
    }

from pathlib import Path

from django import template
from django.utils.safestring import mark_safe

register = template.Library()
ICON_ROOT = Path(__file__).resolve().parents[1] / "static" / "vendor" / "lucide-0.468.0"
ALLOWED_ICONS = {"file-text", "house"}
# 图标文件在进程生命周期内不变，首次读取后缓存，避免每请求重复磁盘 IO。
_ICON_CACHE: dict[str, str] = {}


@register.simple_tag
def icon(name: str) -> str:
    """仅内联仓库中白名单 Lucide SVG，不接受任意路径。"""
    if name not in ALLOWED_ICONS:
        return ""
    svg = _ICON_CACHE.get(name)
    if svg is None:
        svg = (ICON_ROOT / f"{name}.svg").read_text()
        _ICON_CACHE[name] = svg
    return mark_safe(
        svg.replace("<svg ", '<svg aria-hidden="true" focusable="false" class="t-core-icon" ', 1)
    )

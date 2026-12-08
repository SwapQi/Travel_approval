"""导入「项目号 / 项目名称」对照表，供出差审批表项目字段联动选择。

用法（在仓库根目录）：
    set -a && source .env && set +a && \
    env -u LD_LIBRARY_PATH -u LD_PRELOAD .venv/bin/python scripts/import_project_reference.py <xlsx路径>

按首行表头定位「项目号」「项目名称」两列，逐行 update_or_create，可重复执行。
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

import openpyxl  # noqa: E402
from django.db import transaction  # noqa: E402

from apps.travel.models import ProjectReference  # noqa: E402


def main() -> int:
    if len(sys.argv) < 2:
        print("请提供对照表 xlsx 路径。")
        return 1
    path = Path(sys.argv[1])
    if not path.exists():
        print(f"文件不存在：{path}")
        return 1

    workbook = openpyxl.load_workbook(path, data_only=True)
    sheet = workbook[workbook.sheetnames[0]]
    rows = list(sheet.iter_rows(values_only=True))
    header = [str(cell or "").strip() for cell in rows[0]]
    try:
        no_index = header.index("项目号")
        name_index = header.index("项目名称")
    except ValueError:
        print(f"表头缺少「项目号」或「项目名称」：{header}")
        return 1

    created = updated = skipped = 0
    with transaction.atomic():
        for row in rows[1:]:
            project_no = str(row[no_index] or "").strip()
            project_name = str(row[name_index] or "").strip()
            if not project_no or not project_name:
                skipped += 1
                continue
            _, is_created = ProjectReference.objects.update_or_create(
                project_no=project_no, defaults={"project_name": project_name}
            )
            created += int(is_created)
            updated += int(not is_created)
    print(
        f"导入完成：新增 {created} 条，更新 {updated} 条，跳过 {skipped} 条，"
        f"当前共 {ProjectReference.objects.count()} 条。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

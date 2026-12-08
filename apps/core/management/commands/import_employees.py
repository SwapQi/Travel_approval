from django.core.management.base import BaseCommand, CommandError

from apps.core.exceptions import BusinessRuleError
from apps.core.models import User
from apps.core.services import import_employees


class Command(BaseCommand):
    help = "从员工信息 xlsx 批量导入账号：初始密码为工号，首次登录强制修改密码。"

    def add_arguments(self, parser):
        parser.add_argument("xlsx_path", help="员工信息 xlsx 文件路径")

    def handle(self, *args, **options):
        actor = User.objects.filter(is_superuser=True, is_active=True).order_by("pk").first()
        if actor is None:
            raise CommandError("请先创建超级管理员账号。")
        try:
            result = import_employees(options["xlsx_path"], actor)
        except BusinessRuleError as error:
            raise CommandError(str(error)) from None
        except FileNotFoundError:
            raise CommandError("员工数据文件不存在，请检查路径。") from None
        self.stdout.write(
            self.style.SUCCESS(
                f"导入完成：共 {result['total']} 行，新增 {result['created']} 人，"
                f"更新 {result['updated']} 人，跳过 {len(result['skipped'])} 行。"
            )
        )
        for item in result["skipped"]:
            self.stdout.write(f"  第 {item['row']} 行：{item['reason']}")

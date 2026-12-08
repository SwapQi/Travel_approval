from importlib import import_module
from importlib.util import find_spec

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.core.seed import seed_demo


class Command(BaseCommand):
    help = "创建虚构演示数据；账号无初始密码，不导入真实员工。"

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("演示数据只允许在开发环境生成。")
        users = seed_demo()
        for app in settings.APP_NAMES:
            if app == "core":
                continue
            module = f"apps.{app}.seed"
            if find_spec(module):
                import_module(module).seed_demo(users)
        self.stdout.write(
            self.style.SUCCESS("演示数据已生成。使用 changepassword 单独设置演示密码。")
        )

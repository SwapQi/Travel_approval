import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
DEBUG = os.environ.get("DJANGO_DEBUG") == "1"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    raise ImproperlyConfigured("请设置 DJANGO_SECRET_KEY，不得将密钥写入代码。")
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
# 公网 HTTP 预览域名需要显式加入 CSRF 信任来源，否则 POST 会被 Origin 校验拦截。
_DEFAULT_CSRF_ORIGIN = "http://lbfootfish.top:3851"
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", _DEFAULT_CSRF_ORIGIN).split(",")
    if origin.strip()
]
APP_NAMES = ("core", "reports", "travel", "budget", "monthly")
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    *[f"apps.{name}" for name in APP_NAMES],
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.core.middleware.ForcePasswordChangeMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": False,
        # 生产环境用缓存加载器，模板只解析一次；DEBUG 下保留即时刷新便于调试。
        "OPTIONS": {
            "loaders": (
                [
                    "django.template.loaders.filesystem.Loader",
                    "django.template.loaders.app_directories.Loader",
                ]
                if DEBUG
                else [
                    (
                        "django.template.loaders.cached.Loader",
                        [
                            "django.template.loaders.filesystem.Loader",
                            "django.template.loaders.app_directories.Loader",
                        ],
                    )
                ]
            ),
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.navigation",
            ],
        },
    }
]
# 进程内缓存：导航未读数等短时数据，避免每请求重复聚合。
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "travel-approval",
        "TIMEOUT": 60,
    }
}
WSGI_APPLICATION = "config.wsgi.application"
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("PGDATABASE", "travel_approval"),
        "USER": os.environ.get("PGUSER", "ta"),
        "PASSWORD": os.environ.get("PGPASSWORD", ""),
        "HOST": os.environ.get("PGHOST", ""),
        "PORT": os.environ.get("PGPORT", ""),
        # 复用数据库连接，避免每个请求重新建连；Django 会自动丢弃失效连接。
        "CONN_MAX_AGE": int(os.environ.get("PG_CONN_MAX_AGE", "60")),
        "TEST": {"NAME": os.environ.get("PGTESTDATABASE", "test_travel_approval_a")},
    }
}
AUTH_USER_MODEL = "core.User"
AUTH_PASSWORD_VALIDATORS = [
    # 仅要求至少 8 位，不再限制常见密码、纯数字或与账号相似。
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 8},
    },
]
LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "core:login"
LOGIN_REDIRECT_URL = "core:home"
LOGOUT_REDIRECT_URL = "core:login"
SESSION_COOKIE_HTTPONLY = True
# 本地 3851 走 HTTP 时由启动脚本显式设 DJANGO_USE_HTTPS=0；
# 未设置时沿用原规则：DEBUG 关闭即启用 HTTPS 相关安全项。
USE_HTTPS = os.environ.get("DJANGO_USE_HTTPS", "0" if DEBUG else "1") == "1"
SESSION_COOKIE_SECURE = USE_HTTPS
CSRF_COOKIE_SECURE = USE_HTTPS
SECURE_SSL_REDIRECT = USE_HTTPS
# 生产 web 端口仅在 Compose 内网暴露，转发头由 Caddy 覆盖。
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_HSTS_SECONDS = 31536000 if USE_HTTPS else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = USE_HTTPS
SECURE_HSTS_PRELOAD = USE_HTTPS
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SESSION_COOKIE_AGE = 3600
# 关闭每请求写会话，避免每个页面都产生一次 UPDATE；有效期从登录时起算。
SESSION_SAVE_EVERY_REQUEST = False
# TODO(open-item #23-25): 未确认的可见范围默认不开放，只在集中矩阵内调整。
ENABLE_PROVISIONAL_VISIBILITY = False
ENABLE_IDENTITY_SWITCH = False
ALLOW_SELF_APPROVAL = False  # TODO(open-item #26): 采用开发清单的保守默认值。
ADMIN_PATH = os.environ.get("DJANGO_ADMIN_PATH", "system-management/")
# 预估费用 = 人数 × 城市日标准 × 天数；未配置标准时预估恒为 0，不虚构金额。
BUDGET_DAILY_STANDARD = os.environ.get("BUDGET_DAILY_STANDARD", "0")
BUDGET_ESTIMATE_INCLUDE_DAYS = True
# 交通费自动计算：调用隔离运行的 mcp-server-12306 sidecar（独立 Python 环境 + HTTP），
# Django 侧只用标准库 urllib 访问，不新增依赖。关闭或查询失败时保留人工/上次金额。
TRAFFIC_FEE_ENABLED = os.environ.get("TRAFFIC_FEE_ENABLED", "1") == "1"
TRAFFIC_MCP_URL = os.environ.get("TRAFFIC_MCP_URL", "http://127.0.0.1:8011/mcp")
TRAFFIC_MCP_PROTOCOL = os.environ.get("TRAFFIC_MCP_PROTOCOL", "2025-11-25")
TRAFFIC_MCP_TIMEOUT = int(os.environ.get("TRAFFIC_MCP_TIMEOUT", "15"))

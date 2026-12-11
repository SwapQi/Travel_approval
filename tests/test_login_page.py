from datetime import date

import pytest
from django.urls import reverse

from apps.core.models import User

pytestmark = pytest.mark.django_db


def test_login_page_uses_new_background_and_beijing_date(client, monkeypatch):
    fixed = date(2026, 12, 10)
    monkeypatch.setattr("apps.core.views.timezone.localdate", lambda: fixed)

    response = client.get(reverse("core:login"))

    assert response.status_code == 200
    html = response.content.decode()
    assert "core/ui/login-background.webp" in html
    assert "core/ui/login-background-1024.webp" in html
    assert f"{fixed.year}年{fixed.month}月{fixed.day}日" in html
    assert f'datetime="{fixed.isoformat()}"' in html
    assert "星期四" in html
    # 旧四季背景与左右分栏结构已移除。
    assert "core/login/" not in html
    assert "t-login-visual" not in html


def test_login_page_only_offers_employee_password_login(client):
    response = client.get(reverse("core:login"))

    assert response.status_code == 200
    html = response.content.decode()
    assert "工号登录" in html
    # README 要求：仅工号密码、显示密码、初始密码提示和时间，删除宣传语与其他登录方式。
    assert "首次登录后需修改初始密码" in html
    assert "t-login-logo" in html
    assert "core/ui/login-logo.png" in html
    assert "差旅审批管理平台" in html
    for removed in ("SSO", "微信", "二维码", "企业账号", "使用管理员分配的工号"):
        assert removed not in html


def test_login_page_is_self_contained_and_responsive(client):
    response = client.get(reverse("core:login"))

    assert response.status_code == 200
    html = response.content.decode()
    assert 'name="viewport"' in html
    assert "core/tokens.css" in html
    assert "core/login.css" in html
    assert "core/login.js" in html
    assert 'rel="preload"' in html
    assert "t-login-card" in html
    assert "t-login-panel" in html
    assert "t-login-date" in html
    assert "t-login-submit" in html
    assert 'data-password-toggle="id_password"' in html


def test_invalid_login_keeps_redesigned_layout(client):
    response = client.post(
        reverse("core:login"), {"username": "TEST-NOT-EXIST", "password": "wrong-password"}
    )

    assert response.status_code == 200
    html = response.content.decode()
    assert 'class="t-login-alert"' in html
    assert 'class="t-login-date"' in html
    assert 'class="t-login-submit"' in html


def test_login_success_redirects_to_home(client):
    User.objects.create_user(username="TEST-LOGIN", password="demo-pass-2026")

    response = client.post(
        reverse("core:login"), {"username": "TEST-LOGIN", "password": "demo-pass-2026"}
    )

    assert response.status_code == 302
    assert response.url == reverse("core:home")


@pytest.mark.parametrize(
    "asset",
    [
        "core/ui/login-background.webp",
        "core/ui/login-background-1024.webp",
        "core/ui/petal.svg",
    ],
)
def test_login_static_assets_exist(asset, settings):
    path = settings.BASE_DIR / "apps/core/static" / asset
    assert path.is_file()

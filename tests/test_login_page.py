from datetime import date

import pytest
from django.urls import reverse

from apps.core.models import User
from apps.core.views import season_for_month

pytestmark = pytest.mark.django_db

MONTH_SEASONS = {
    1: "winter",
    2: "winter",
    3: "spring",
    4: "spring",
    5: "spring",
    6: "summer",
    7: "summer",
    8: "summer",
    9: "autumn",
    10: "autumn",
    11: "autumn",
    12: "winter",
}


@pytest.mark.parametrize(("month", "season"), MONTH_SEASONS.items())
def test_season_for_month(month, season):
    assert season_for_month(month) == season


@pytest.mark.parametrize(("month", "season"), MONTH_SEASONS.items())
def test_login_page_matches_season_and_shows_full_date(client, monkeypatch, month, season):
    fixed = date(2026, month, 15)
    monkeypatch.setattr("apps.core.views.timezone.localdate", lambda: fixed)

    response = client.get(reverse("core:login"))

    assert response.status_code == 200
    html = response.content.decode()
    assert f'data-season="{season}"' in html
    assert f"core/login/{season}.png" in html
    assert f"{fixed.year}年{fixed.month}月{fixed.day}日" in html
    assert f'datetime="{fixed.isoformat()}"' in html
    for other in set(MONTH_SEASONS.values()) - {season}:
        assert f"core/login/{other}.png" not in html
    # 左侧只保留一张季节图，不再叠加品牌与文案。
    assert "t-login-brand" not in html
    assert "t-login-copy" not in html
    assert "t-login-chip" not in html


def test_login_page_is_self_contained_and_responsive(client):
    response = client.get(reverse("core:login"))

    assert response.status_code == 200
    html = response.content.decode()
    assert 'name="viewport"' in html
    assert "core/login.css" in html
    assert "core/login.js" in html
    assert 'rel="preload"' in html
    assert "t-login-date" in html
    assert "t-login-submit" in html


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


@pytest.mark.parametrize("season", ["spring", "summer", "autumn", "winter"])
def test_season_image_assets_exist(season, settings):
    path = settings.BASE_DIR / "apps/core/static/core/login" / f"{season}.png"
    assert path.is_file()

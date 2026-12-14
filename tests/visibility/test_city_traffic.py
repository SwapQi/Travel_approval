"""城市搜索与交通费试算接口的可见性断言。

- 城市搜索：任意登录用户可用，未登录一律 302。
- 交通费试算：仅限范围内部门、在职且有部门的用户；其余 403。
"""

import json
from datetime import date, timedelta

import pytest
from django.urls import reverse

from apps.core.api import City, Department, User

pytestmark = pytest.mark.django_db


def make_dept(code, name, *, in_scope=True):
    return Department.objects.create(code=code, name=name, in_scope=in_scope)


def make_user(code, name, *, department=None, **kwargs):
    return User.objects.create(username=code, display_name=name, department=department, **kwargs)


def test_city_search_denies_anonymous(client):
    assert client.get(reverse("core:city-search"), {"q": "上海"}).status_code == 302


@pytest.mark.parametrize("kind", ["admin", "initiator", "outsider"])
def test_city_search_allows_any_logged_in_user(client, factory, kind):
    data = factory()
    users = {"admin": data.admin, "initiator": data.initiator, "outsider": data.outsider}
    client.force_login(users[kind])
    assert client.get(reverse("core:city-search"), {"q": "上海"}).status_code == 200


def test_city_search_allows_out_of_scope_user(client, factory):
    factory()
    out_scope = make_dept("TEST-OUT", "范围外部门", in_scope=False)
    user = make_user("TEST-OUT-CITY", "范围外人员", department=out_scope)
    client.force_login(user)
    # 城市候选属基础数据，不受预算范围限制。
    assert client.get(reverse("core:city-search"), {"q": "上海"}).status_code == 200


def _payload():
    city = City.objects.get(name="北京")
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    return {
        "departure_city": str(city.pk),
        "rows": [
            {
                "from_city": str(city.pk),
                "to_city": str(city.pk),
                "starts_on": tomorrow,
                "ends_on": tomorrow,
            }
        ],
    }


def test_traffic_estimate_denies_anonymous(client):
    response = client.post(
        reverse("travel:traffic-fee-estimate"),
        data=json.dumps(_payload()),
        content_type="application/json",
    )
    assert response.status_code == 302


def test_traffic_estimate_rejects_out_of_scope_or_departmentless(client, factory):
    factory()
    out_scope = make_dept("TEST-OUT", "范围外部门", in_scope=False)
    out_user = make_user("TEST-OUT-TRAFFIC", "范围外人员", department=out_scope)
    no_dept_user = make_user("TEST-NODEPT-TRAFFIC", "无部门人员")
    for user in (out_user, no_dept_user):
        client.force_login(user)
        response = client.post(
            reverse("travel:traffic-fee-estimate"),
            data=json.dumps(_payload()),
            content_type="application/json",
        )
        assert response.status_code == 403


def test_traffic_estimate_allows_in_scope_user(client, factory):
    data = factory()
    client.force_login(data.initiator)
    response = client.post(
        reverse("travel:traffic-fee-estimate"),
        data=json.dumps(_payload()),
        content_type="application/json",
    )
    assert response.status_code == 200
    body = response.json()
    # 测试环境默认关闭实时取价，接口返回可用的失败说明而非报错。
    assert body["ok"] is False
    assert body["error"] == "交通费自动计算未启用"

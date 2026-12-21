"""城市集合表、行程串联校验与 12306 交通费自动计算的单元测试。"""

import json
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.core.api import City
from apps.travel.forms import ItineraryForms
from apps.travel.traffic import (
    TrafficError,
    apply_to_request,
    build_legs,
    estimate_round_trip,
    max_g_second_class_price,
)

pytestmark = pytest.mark.django_db


def city(name):
    return City.objects.get(name=name)


# ---------------------------------------------------------------- 城市搜索接口


def test_city_search_requires_login(client):
    assert client.get(reverse("core:city-search"), {"q": "上海"}).status_code == 302


def test_city_search_matches_name_pinyin_and_short(client, factory):
    data = factory()
    client.force_login(data.initiator)
    url = reverse("core:city-search")

    by_name = client.get(url, {"q": "上海"}).json()["results"]
    assert by_name and by_name[0]["name"] == "上海"
    assert by_name[0]["pk"] == str(city("上海").pk)

    # 拼音全拼与简拼同样可搜到。
    assert any(
        item["name"] == "上海" for item in client.get(url, {"q": "shanghai"}).json()["results"]
    )
    assert any(item["name"] == "上海" for item in client.get(url, {"q": "sh"}).json()["results"])


def test_city_search_empty_query_prefers_major_cities(client, factory):
    data = factory()
    City.objects.filter(name="上海").update(is_major=True)
    client.force_login(data.initiator)
    results = client.get(reverse("core:city-search"), {"q": ""}).json()["results"]
    assert results[0]["name"] == "上海"
    assert results[0]["is_major"] is True


def test_city_search_excludes_inactive(client, factory):
    data = factory()
    City.objects.filter(name="上海").update(active=False)
    client.force_login(data.initiator)
    results = client.get(reverse("core:city-search"), {"q": "上海"}).json()["results"]
    assert all(item["name"] != "上海" for item in results)


# ---------------------------------------------------------------- 行程串联校验


def _formset(req, rows):
    data = {
        "itineraries-TOTAL_FORMS": str(len(rows)),
        "itineraries-INITIAL_FORMS": "0",
        "itineraries-MIN_NUM_FORMS": "1",
        "itineraries-MAX_NUM_FORMS": "1000",
    }
    for index, row in enumerate(rows):
        for key, value in row.items():
            data[f"itineraries-{index}-{key}"] = value
    return ItineraryForms(data, instance=req, prefix="itineraries")


def _row(from_name, to_name, starts_on, ends_on):
    return {
        "from_city": str(city(from_name).pk),
        "to_city": str(city(to_name).pk),
        "starts_on": starts_on,
        "ends_on": ends_on,
        "task": "现场工作",
    }


def test_itinerary_formset_accepts_chained_rows(factory):
    data = factory(approved=False)
    data.req.departure_city = city("北京")
    data.req.save(update_fields=["departure_city"])
    formset = _formset(
        data.req,
        [
            _row("北京", "上海", "2026-12-20", "2026-12-21"),
            _row("上海", "杭州", "2026-12-22", "2026-12-23"),
        ],
    )
    assert formset.is_valid(), formset.non_form_errors()


def test_itinerary_formset_rejects_overlap(factory):
    data = factory(approved=False)
    data.req.departure_city = city("北京")
    data.req.save(update_fields=["departure_city"])
    formset = _formset(
        data.req,
        [
            _row("北京", "上海", "2026-12-20", "2026-12-23"),
            _row("上海", "杭州", "2026-12-22", "2026-12-24"),
        ],
    )
    assert not formset.is_valid()
    assert "行程日期不可重叠" in " ".join(formset.non_form_errors())


def test_itinerary_formset_requires_first_leg_from_departure(factory):
    data = factory(approved=False)
    data.req.departure_city = city("北京")
    data.req.save(update_fields=["departure_city"])
    formset = _formset(data.req, [_row("上海", "杭州", "2026-12-20", "2026-12-21")])
    assert not formset.is_valid()
    assert "首段行程的出发城市必须与单据出发城市一致" in " ".join(formset.non_form_errors())


def test_itinerary_formset_requires_segments_to_connect(factory):
    data = factory(approved=False)
    data.req.departure_city = city("北京")
    data.req.save(update_fields=["departure_city"])
    formset = _formset(
        data.req,
        [
            _row("北京", "上海", "2026-12-20", "2026-12-21"),
            _row("南京", "杭州", "2026-12-22", "2026-12-23"),
        ],
    )
    assert not formset.is_valid()
    assert "行程需逐段衔接" in " ".join(formset.non_form_errors())


# ---------------------------------------------------------------- 交通费试算接口


def _traffic_payload(departure="北京", rows=None):
    if rows is None:
        start = date.today() + timedelta(days=1)
        rows = [("北京", "上海", start.isoformat(), (start + timedelta(days=2)).isoformat())]
    return {
        "departure_city": str(city(departure).pk),
        "rows": [
            {
                "from_city": str(city(from_name).pk),
                "to_city": str(city(to_name).pk),
                "starts_on": starts_on,
                "ends_on": ends_on,
            }
            for from_name, to_name, starts_on, ends_on in rows
        ],
    }


def test_traffic_estimate_returns_computed_total(client, factory, monkeypatch):
    data = factory(approved=False)
    client.force_login(data.initiator)
    captured = {}

    def fake_estimate(departure, rows):
        captured["departure"] = departure
        captured["rows"] = rows
        return {
            "ok": True,
            "total": Decimal("1255.00"),
            "legs": [
                {"from": "北京", "to": "上海", "date": "2026-12-20", "price": "697.00"},
                {"from": "上海", "to": "北京", "date": "2026-12-22", "price": "558.00"},
            ],
            "error": None,
        }

    monkeypatch.setattr("apps.travel.views.estimate_round_trip", fake_estimate)
    response = client.post(
        reverse("travel:traffic-fee-estimate"),
        data=json.dumps(_traffic_payload()),
        content_type="application/json",
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["total"] == "1255.00"
    assert captured["departure"].name == "北京"
    assert captured["rows"][0]["from_city"].name == "北京"


def test_traffic_estimate_rejects_missing_city(client, factory):
    data = factory(approved=False)
    client.force_login(data.initiator)
    payload = _traffic_payload()
    payload["rows"][0]["from_city"] = ""
    response = client.post(
        reverse("travel:traffic-fee-estimate"),
        data=json.dumps(payload),
        content_type="application/json",
    )
    assert response.status_code == 200
    assert response.json() == {
        "ok": False,
        "total": "0.00",
        "legs": [],
        "error": "请先选择行程城市",
    }


def test_traffic_estimate_rejects_past_date(client, factory):
    data = factory(approved=False)
    client.force_login(data.initiator)
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    response = client.post(
        reverse("travel:traffic-fee-estimate"),
        data=json.dumps(_traffic_payload(rows=[("北京", "上海", yesterday, yesterday)])),
        content_type="application/json",
    )
    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert response.json()["error"] == "行程日期不能早于今天"


# ---------------------------------------------------------------- 取价与汇总


def test_build_legs_chains_one_way_and_returns(factory):
    departure = city("北京")
    rows = [
        {
            "from_city": city("北京"),
            "to_city": city("上海"),
            "starts_on": date(2026, 12, 20),
            "ends_on": date(2026, 12, 21),
        },
        {
            "from_city": city("上海"),
            "to_city": city("杭州"),
            "starts_on": date(2026, 12, 21),
            "ends_on": date(2026, 12, 22),
        },
    ]
    legs = build_legs(departure, rows)
    assert [(leg["from_city"].name, leg["to_city"].name) for leg in legs] == [
        ("北京", "上海"),
        ("上海", "杭州"),
        ("杭州", "北京"),
    ]
    assert legs[-1]["date"] == date(2026, 12, 22)


def test_build_legs_skips_return_when_itinerary_already_closed(factory):
    """末段已回到出发城市时行程已闭环，不再补一段自身返程。"""
    departure = city("北京")
    rows = [
        {
            "from_city": city("北京"),
            "to_city": city("上海"),
            "starts_on": date(2026, 12, 20),
            "ends_on": date(2026, 12, 21),
        },
        {
            "from_city": city("上海"),
            "to_city": city("北京"),
            "starts_on": date(2026, 12, 21),
            "ends_on": date(2026, 12, 22),
        },
    ]
    legs = build_legs(departure, rows)
    assert [(leg["from_city"].name, leg["to_city"].name) for leg in legs] == [
        ("北京", "上海"),
        ("上海", "北京"),
    ]


def test_estimate_sums_highest_price_per_leg(settings, factory, monkeypatch):
    settings.TRAFFIC_FEE_ENABLED = True
    prices = {
        ("北京", "上海"): (Decimal("697.00"), "G1"),
        ("上海", "北京"): (Decimal("558.00"), "G2"),
    }

    def fake_price(from_city, to_city, day):
        return prices[(from_city.name, to_city.name)]

    monkeypatch.setattr("apps.travel.traffic.max_g_second_class_price", fake_price)
    rows = [
        {
            "from_city": city("北京"),
            "to_city": city("上海"),
            "starts_on": date(2026, 12, 20),
            "ends_on": date(2026, 12, 22),
        }
    ]
    result = estimate_round_trip(city("北京"), rows)
    assert result["ok"] is True
    assert result["total"] == Decimal("1255.00")
    assert [leg["price"] for leg in result["legs"]] == ["697.00", "558.00"]


def test_estimate_keeps_going_when_one_leg_fails(settings, factory, monkeypatch):
    settings.TRAFFIC_FEE_ENABLED = True

    def fake_price(from_city, to_city, day):
        if to_city.name == "北京":
            raise TrafficError("无 G 字头二等座票价")
        return Decimal("697.00"), "G1"

    monkeypatch.setattr("apps.travel.traffic.max_g_second_class_price", fake_price)
    rows = [
        {
            "from_city": city("北京"),
            "to_city": city("上海"),
            "starts_on": date(2026, 12, 20),
            "ends_on": date(2026, 12, 22),
        }
    ]
    result = estimate_round_trip(city("北京"), rows)
    assert result["ok"] is False
    assert result["total"] == Decimal("697.00")
    assert "无 G 字头二等座票价" in result["error"]


def test_estimate_disabled_does_not_query(settings, factory):
    settings.TRAFFIC_FEE_ENABLED = False
    result = estimate_round_trip(city("北京"), [])
    assert result["ok"] is False
    assert result["error"] == "交通费自动计算未启用"


def test_max_price_only_counts_g_second_class(factory, monkeypatch):
    monkeypatch.setattr(
        "apps.travel.traffic.query_tickets",
        lambda *args, **kwargs: {
            "success": True,
            "trains": [
                {"train_no": "G1", "prices": {"二等座": "553.0"}},
                {"train_no": "G2", "prices": {"二等座": "697.0"}},
                {"train_no": "D3", "prices": {"二等座": "900.0"}},
                {"train_no": "G4", "prices": {"一等座": "1100.0"}},
            ],
        },
    )
    price, train_no = max_g_second_class_price(city("北京"), city("上海"), date(2026, 12, 20))
    assert price == Decimal("697.0")
    assert train_no == "G2"


def test_max_price_uses_city_name_without_station_code(monkeypatch, factory):
    City.objects.filter(name="上海").update(station_code="", station_name="")
    seen = {}

    def fake_tickets(from_ref, to_ref, day):
        seen["refs"] = (from_ref, to_ref)
        return {"success": True, "trains": [{"train_no": "G1", "prices": {"二等座": "553.0"}}]}

    monkeypatch.setattr("apps.travel.traffic.query_tickets", fake_tickets)
    price, train_no = max_g_second_class_price(city("北京"), city("上海"), date(2026, 12, 20))
    assert price == Decimal("553.0")
    assert train_no == "G1"
    assert seen["refs"] == ("BJP", "上海")


def test_max_price_reports_city_without_station(monkeypatch, factory):
    City.objects.filter(name="上海").update(station_code="", station_name="")
    monkeypatch.setattr(
        "apps.travel.traffic.query_tickets",
        lambda *args, **kwargs: {"success": False, "message": "站点不存在", "trains": []},
    )
    monkeypatch.setattr(
        "apps.travel.traffic.query_transfers",
        lambda *args, **kwargs: {"success": False, "transfers": []},
    )
    with pytest.raises(TrafficError, match="上海 未匹配到火车站"):
        max_g_second_class_price(city("北京"), city("上海"), date(2026, 12, 20))


def test_max_price_falls_back_to_transfer_without_direct(monkeypatch, factory):
    monkeypatch.setattr(
        "apps.travel.traffic.query_tickets",
        lambda *args, **kwargs: {"success": False, "message": "未找到该线路的余票", "trains": []},
    )
    monkeypatch.setattr(
        "apps.travel.traffic.query_transfers",
        lambda *args, **kwargs: {
            "success": True,
            "transfers": [
                {
                    "middle_station": "武汉",
                    "segments": [
                        {"train_code": "G1", "prices": {"二等座": "300.0"}},
                        {"train_code": "G2", "prices": {"二等座": "400.0"}},
                    ],
                }
            ],
        },
    )
    price, train_no = max_g_second_class_price(city("株洲"), city("榆林"), date(2026, 12, 20))
    assert price == Decimal("700.0")
    assert train_no == "G1+G2"


def test_max_price_prefers_all_g_transfer_plan(monkeypatch, factory):
    monkeypatch.setattr(
        "apps.travel.traffic.query_tickets",
        lambda *args, **kwargs: {
            "success": True,
            "trains": [{"train_no": "D1", "prices": {"二等座": "800.0"}}],
        },
    )
    monkeypatch.setattr(
        "apps.travel.traffic.query_transfers",
        lambda *args, **kwargs: {
            "success": True,
            "transfers": [
                {
                    "segments": [
                        {"train_code": "G1", "prices": {"二等座": "500.0"}},
                        {"train_code": "D2", "prices": {"二等座": "900.0"}},
                    ],
                },
                {
                    "segments": [
                        {"train_code": "G3", "prices": {"二等座": "600.0"}},
                        {"train_code": "G4", "prices": {"二等座": "700.0"}},
                    ],
                },
            ],
        },
    )
    price, train_no = max_g_second_class_price(city("株洲"), city("榆林"), date(2026, 12, 20))
    assert price == Decimal("1300.0")
    assert train_no == "G3+G4"


def test_max_price_raises_when_no_direct_or_transfer(monkeypatch, factory):
    monkeypatch.setattr(
        "apps.travel.traffic.query_tickets",
        lambda *args, **kwargs: {"success": False, "trains": []},
    )
    monkeypatch.setattr(
        "apps.travel.traffic.query_transfers",
        lambda *args, **kwargs: {"success": False, "transfers": []},
    )
    with pytest.raises(TrafficError, match="查询无结果"):
        max_g_second_class_price(city("株洲"), city("榆林"), date(2026, 12, 20))


def test_apply_to_request_writes_fee_only_when_successful(factory, monkeypatch):
    data = factory(approved=False)
    data.req.departure_city = city("北京")
    data.req.save(update_fields=["departure_city"])
    data.req.itineraries.create(
        starts_on=date(2026, 12, 20),
        ends_on=date(2026, 12, 22),
        from_city=city("北京"),
        to_city=city("上海"),
        task="现场工作",
    )

    monkeypatch.setattr(
        "apps.travel.traffic.estimate_for_request",
        lambda req: {"ok": True, "total": Decimal("1255.00"), "legs": [], "error": None},
    )
    apply_to_request(data.req)
    data.req.refresh_from_db()
    assert data.req.traffic_fee == Decimal("1255.00")

    # 失败时保留上次金额，不清零。
    monkeypatch.setattr(
        "apps.travel.traffic.estimate_for_request",
        lambda req: {"ok": False, "total": Decimal("0.00"), "legs": [], "error": "失败"},
    )
    apply_to_request(data.req)
    data.req.refresh_from_db()
    assert data.req.traffic_fee == Decimal("1255.00")


# ---------------------------------------------------------------- 694 城数据


def test_city_catalog_seeds_all_694_cities(db):
    assert City.objects.count() == 694
    assert not City.objects.filter(pinyin="").exists()


def test_city_catalog_fixes_polyphonic_pinyin(db):
    expected = {
        "昌都": "changdu",
        "朝阳": "chaoyang",
        "天长": "tianchang",
        "宜都": "yidu",
        "什邡": "shifang",
        "芒市": "mangshi",
    }
    for name, pinyin in expected.items():
        row = City.objects.get(name=name)
        assert row.pinyin == pinyin
        assert row.py_short


def test_city_search_finds_county_level_city(client, factory):
    data = factory()
    client.force_login(data.initiator)
    results = client.get(reverse("core:city-search"), {"q": "shenmu"}).json()["results"]
    assert [item["name"] for item in results] == ["神木"]
    assert City.objects.get(name="神木").station_code == "HMY"

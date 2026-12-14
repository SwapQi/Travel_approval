"""补种全国 694 个城市（含县级市），并清理旧车站口径的冗余城市。

0011 的种子只有 431 个「12306 有车站的城市」，含万象、磨丁等境外车站与
重庆各区县等非「市」条目；本次按行政区划补齐到 694 个
（4 直辖市 + 293 地级市 + 397 县级市），并刷新拼音与代表车站。

- 只更新城市基础字段，不重置 ``is_major`` 与 ``active``，对已有库幂等。
- 不在 694 清单内的旧城市：未被单据引用则删除，已被引用则停用，
  保证可搜索城市集合恰好 694 个且不破坏外键。
"""

from django.db import migrations

from apps.core.city_data import CITY_ROWS


def expand_cities(apps, schema_editor):
    City = apps.get_model("core", "City")
    for name, pinyin, py_short, station_name, station_code in CITY_ROWS:
        City.objects.update_or_create(
            name=name,
            defaults={
                "pinyin": pinyin,
                "py_short": py_short,
                "station_name": station_name,
                "station_code": station_code,
            },
        )


def prune_legacy_cities(apps, schema_editor):
    City = apps.get_model("core", "City")
    Itinerary = apps.get_model("core", "Itinerary")
    TravelRequest = apps.get_model("core", "TravelRequest")
    names = {row[0] for row in CITY_ROWS}
    stale = City.objects.exclude(name__in=names)
    referenced = set(
        Itinerary.objects.filter(from_city__in=stale).values_list("from_city_id", flat=True)
    )
    referenced |= set(
        Itinerary.objects.filter(to_city__in=stale).values_list("to_city_id", flat=True)
    )
    referenced |= set(
        TravelRequest.objects.filter(departure_city__in=stale).values_list(
            "departure_city_id", flat=True
        )
    )
    stale.filter(pk__in=referenced).update(active=False)
    stale.exclude(pk__in=referenced).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0011_city_and_itinerary_cities"),
    ]

    operations = [
        migrations.RunPython(expand_cities, migrations.RunPython.noop),
        migrations.RunPython(prune_legacy_cities, migrations.RunPython.noop),
    ]

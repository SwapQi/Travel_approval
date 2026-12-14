"""新增城市基础表，并把行程的城市文本改为「出发城市 / 到达城市」外键。

存量行程只有目的城市文本，回填规则：每段到达城市按名称匹配 City；
出发城市取上一段的到达城市，首段缺失真实出发地时与首段到达城市相同，
单据出发城市留空，由用户在编辑时补填。
"""

import django.db.models.deletion
from django.db import migrations, models

from apps.core.city_data import CITY_ROWS


def seed_cities(apps, schema_editor):
    City = apps.get_model("core", "City")
    City.objects.bulk_create(
        [
            City(
                name=name,
                pinyin=pinyin,
                py_short=py_short,
                station_name=station_name,
                station_code=station_code,
            )
            for name, pinyin, py_short, station_name, station_code in CITY_ROWS
        ],
        ignore_conflicts=True,
    )


def backfill_itineraries(apps, schema_editor):
    City = apps.get_model("core", "City")
    Itinerary = apps.get_model("core", "Itinerary")
    TravelRequest = apps.get_model("core", "TravelRequest")
    city_by_name = {city.name: city for city in City.objects.all()}

    def lookup(name):
        text = (name or "").strip()
        city = city_by_name.get(text)
        if city is None and text.endswith("市"):
            city = city_by_name.get(text[:-1])
        if city is None:
            city, _ = City.objects.get_or_create(name=text or "未填写")
            city_by_name[city.name] = city
        return city

    for req in TravelRequest.objects.all():
        previous = None
        rows = list(Itinerary.objects.filter(request=req).order_by("starts_on", "id"))
        for row in rows:
            arrival = lookup(row.city)
            departure = previous or arrival
            Itinerary.objects.filter(pk=row.pk).update(
                from_city=departure, to_city=arrival
            )
            previous = arrival


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0010_auditlog_audit_log_created_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="City",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("name", models.CharField(max_length=60, unique=True, verbose_name="城市名称")),
                ("pinyin", models.CharField(blank=True, max_length=80, verbose_name="拼音")),
                ("py_short", models.CharField(blank=True, max_length=40, verbose_name="简拼")),
                (
                    "station_name",
                    models.CharField(blank=True, max_length=80, verbose_name="代表车站"),
                ),
                (
                    "station_code",
                    models.CharField(blank=True, max_length=10, verbose_name="车站三字码"),
                ),
                (
                    "is_major",
                    models.BooleanField(default=False, verbose_name="主要（一线）城市"),
                ),
                ("active", models.BooleanField(default=True, verbose_name="启用")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "verbose_name": "城市",
                "verbose_name_plural": "城市",
                "ordering": ["name"],
            },
        ),
        migrations.AddField(
            model_name="travelrequest",
            name="departure_city",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="core.city",
                verbose_name="出发城市",
            ),
        ),
        migrations.AddField(
            model_name="itinerary",
            name="from_city",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="core.city",
                verbose_name="出发城市",
            ),
        ),
        migrations.AddField(
            model_name="itinerary",
            name="to_city",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="core.city",
                verbose_name="到达城市",
            ),
        ),
        migrations.RunPython(seed_cities, migrations.RunPython.noop),
        migrations.RunPython(backfill_itineraries, migrations.RunPython.noop),
        migrations.RemoveField(model_name="itinerary", name="city"),
        migrations.AlterField(
            model_name="itinerary",
            name="from_city",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="core.city",
                verbose_name="出发城市",
            ),
        ),
        migrations.AlterField(
            model_name="itinerary",
            name="to_city",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="core.city",
                verbose_name="到达城市",
            ),
        ),
    ]

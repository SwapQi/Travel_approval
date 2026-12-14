"""主要城市并入统一 City 表：把 MajorCity 的名称标记到 City.is_major 后删除旧表。"""

from django.db import migrations


def mark_major_cities(apps, schema_editor):
    City = apps.get_model("core", "City")
    MajorCity = apps.get_model("budget", "MajorCity")
    for name in MajorCity.objects.values_list("name", flat=True):
        text = (name or "").strip()
        if not text:
            continue
        city = City.objects.filter(name=text).first()
        if city is None and text.endswith("市"):
            city = City.objects.filter(name=text[:-1]).first()
        if city is None:
            city = City.objects.create(name=text)
        if not city.is_major:
            city.is_major = True
            city.save(update_fields=["is_major"])


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0011_city_and_itinerary_cities"),
        ("budget", "0003_meal_allowance"),
    ]

    operations = [
        migrations.RunPython(mark_major_cities, migrations.RunPython.noop),
        migrations.DeleteModel(name="MajorCity"),
    ]

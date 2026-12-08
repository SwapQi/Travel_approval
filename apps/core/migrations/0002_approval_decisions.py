from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="costapproval",
            name="approved",
            field=models.BooleanField(default=True),
        ),
        migrations.RemoveField(
            model_name="travelrequest",
            name="coordinating_opinion",
        ),
        migrations.RemoveField(
            model_name="travelrequest",
            name="traveler_department_opinion",
        ),
    ]

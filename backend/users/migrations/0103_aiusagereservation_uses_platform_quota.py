from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('users', '0102_label_historical_broadcast_preferences')]

    operations = [
        migrations.AddField(
            model_name='aiusagereservation',
            name='uses_platform_quota',
            field=models.BooleanField(default=True),
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("knowledge_builder", "0015_streaming_cold_start"),
    ]

    operations = [
        migrations.AddField(
            model_name="atommicrolesson",
            name="key_terms",
            field=models.JSONField(blank=True, default=list),
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('knowledge_builder', '0016_atommicrolesson_key_terms'),
    ]

    operations = [
        migrations.AddField(
            model_name='atommicrolesson',
            name='scenario_decision',
            field=models.JSONField(blank=True, null=True),
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('knowledge_builder', '0017_atommicrolesson_scenario_decision')]

    operations = [
        migrations.AddField(
            model_name='atommicrolesson',
            name='stage_script',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]

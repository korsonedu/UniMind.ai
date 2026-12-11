from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('knowledge_builder', '0020_atommicrolesson_cache_slots')]

    operations = [
        migrations.AddField(
            model_name='atommicrolesson',
            name='previous_stage_script',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name='atommicrolesson',
            name='failure_reason',
            field=models.CharField(blank=True, default='', max_length=128),
        ),
        migrations.AlterField(
            model_name='atommicrolesson',
            name='quick_check',
            field=models.JSONField(blank=True, default=dict, null=True),
        ),
    ]

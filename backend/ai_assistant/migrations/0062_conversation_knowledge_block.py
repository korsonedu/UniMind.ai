from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('ai_assistant', '0061_clear_detached_question_provenance')]

    operations = [
        migrations.AddField(
            model_name='conversation', name='knowledge_block_id',
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='conversation', name='block_stage_id',
            field=models.CharField(blank=True, default='', max_length=60),
        ),
        migrations.AddField(
            model_name='conversation', name='block_version_id',
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name='conversation',
            constraint=models.UniqueConstraint(fields=('project', 'knowledge_block_id'), name='unique_project_block_chat'),
        ),
    ]

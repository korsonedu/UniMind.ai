from django.db import migrations, models
from django.db.models import Count


def backfill_progress(apps, schema_editor):
    build_model = apps.get_model('knowledge_builder', 'KnowledgeTreeBuild')
    builds = build_model.objects.using(schema_editor.connection.alias)
    batch = []

    def record(build, planned, completed, progressed_at=None):
        if planned:
            build.planned_blocks = planned
            build.completed_blocks = completed
            build.last_progress_at = progressed_at
            batch.append(build)
        if len(batch) == 200:
            flush()

    def flush():
        builds.bulk_update(batch, ['planned_blocks', 'completed_blocks', 'last_progress_at'])
        batch.clear()

    published = builds.filter(status='COMPLETED').only('completed_at').annotate(block_total=Count('blocks'))
    for build in published.iterator(chunk_size=200):
        record(build, build.block_total, build.block_total, build.completed_at)

    unfinished = builds.exclude(status='COMPLETED').exclude(checkpoint={}).only('checkpoint')
    for build in unfinished.iterator(chunk_size=200):
        stages = build.checkpoint.get('mother_tree_v1', {}).get('stages', {})
        graph = stages.get('blocks_and_graph', {})
        record(build, len(graph.get('blocks', [])), len(stages.get('block_internals', {})))
    flush()


class Migration(migrations.Migration):
    dependencies = [('knowledge_builder', '0013_allow_additional_block_steps')]

    operations = [
        migrations.AddField(
            model_name='knowledgetreebuild', name='run_id', field=models.UUIDField(editable=False, null=True),
        ),
        migrations.AddField(
            model_name='knowledgetreebuild', name='planned_blocks', field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='knowledgetreebuild', name='completed_blocks', field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='knowledgetreebuild', name='last_progress_at', field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='knowledgetreebuild', name='stop_reason', field=models.CharField(blank=True, default='', max_length=64),
        ),
        migrations.AlterField(
            model_name='knowledgetreebuild', name='status',
            field=models.CharField(
                choices=[('PENDING', 'Pending'), ('RUNNING', 'Running'), ('COMPLETED', 'Completed'),
                         ('FAILED', 'Failed'), ('PAUSED', 'Paused'), ('CANCELLED', 'Cancelled')],
                default='PENDING',
                max_length=20,
            ),
        ),
        migrations.RunPython(backfill_progress, migrations.RunPython.noop),
    ]

from itertools import batched

from django.db import migrations, models


def archive_points(apps, schema_editor):
    activity = apps.get_model('courses', 'LearningActivity')
    archive = apps.get_model('courses', 'HistoricalCourseElo')
    alias = schema_editor.connection.alias
    rows = activity.objects.using(alias).exclude(elo_earned=0).values_list('pk', 'elo_earned')
    for batch in batched(rows.iterator(chunk_size=500), 500):
        archive.objects.using(alias).bulk_create([
            archive(activity_id=pk, points=points) for pk, points in batch
        ])


def restore_points(apps, schema_editor):
    activity = apps.get_model('courses', 'LearningActivity')
    archive = apps.get_model('courses', 'HistoricalCourseElo')
    alias = schema_editor.connection.alias
    rows = archive.objects.using(alias).values_list('activity_id', 'points')
    for batch in batched(rows.iterator(chunk_size=500), 500):
        activity.objects.using(alias).bulk_update(
            [activity(pk=pk, elo_earned=points) for pk, points in batch], ['elo_earned'],
        )


class Migration(migrations.Migration):
    dependencies = [('courses', '0034_merge_20261126_0014')]
    operations = [
        migrations.CreateModel(
            name='HistoricalCourseElo',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('points', models.IntegerField()),
                ('activity', models.OneToOneField(on_delete=models.CASCADE, to='courses.learningactivity')),
            ],
        ),
        migrations.RunPython(archive_points, restore_points),
        migrations.RemoveField(model_name='learningactivity', name='elo_earned'),
    ]

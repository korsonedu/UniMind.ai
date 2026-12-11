from django.db import migrations, models


def normalize_legacy_slots(apps, schema_editor):
    lessons = apps.get_model('knowledge_builder', 'AtomMicroLesson').objects.using(schema_editor.connection.alias)
    lessons.exclude(learner_level__in=('novice', 'review')).update(learner_level='novice')
    lessons.exclude(style__in=('balanced', 'intuition', 'exam', 'visual')).update(style='balanced')


class Migration(migrations.Migration):
    dependencies = [('knowledge_builder', '0019_atommicrolesson_learner_level')]

    operations = [
        migrations.RemoveConstraint(model_name='atommicrolesson', name='kb_lesson_atom_learner_level'),
        migrations.AddField(
            model_name='atommicrolesson', name='needs_refresh', field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='atommicrolesson', name='stale_reason',
            field=models.CharField(max_length=64, blank=True, default=''),
        ),
        migrations.RunPython(normalize_legacy_slots, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='atommicrolesson',
            constraint=models.UniqueConstraint(fields=('build', 'atom', 'learner_level', 'style'), name='kb_lesson_cache_slot'),
        ),
    ]

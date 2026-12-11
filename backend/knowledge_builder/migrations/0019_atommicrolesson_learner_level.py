import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('knowledge_builder', '0018_atommicrolesson_stage_script')]

    operations = [
        migrations.AddField(
            model_name='atommicrolesson',
            name='learner_level',
            field=models.CharField(choices=[('novice', 'novice'), ('review', 'review')], default='novice', max_length=8),
        ),
        migrations.AlterField(
            model_name='atommicrolesson',
            name='atom',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='micro_lessons',
                                    to='knowledge_builder.treeatompoint'),
        ),
        migrations.AddConstraint(
            model_name='atommicrolesson',
            constraint=models.UniqueConstraint(fields=('atom', 'learner_level'), name='kb_lesson_atom_learner_level'),
        ),
        migrations.AddConstraint(
            model_name='atommicrolesson',
            constraint=models.UniqueConstraint(fields=('atom', 'version'), name='kb_lesson_atom_version'),
        ),
    ]

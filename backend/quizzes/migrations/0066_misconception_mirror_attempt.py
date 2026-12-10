from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('quizzes', '0065_label_historical_prompt_template_versions'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='MisconceptionMirrorAttempt',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('question_id', models.PositiveBigIntegerField(blank=True, null=True)),
                ('scope_key', models.CharField(max_length=96)),
                ('bug_id', models.CharField(max_length=128)),
                ('bug_name', models.CharField(max_length=16)),
                ('payload', models.JSONField()),
                ('resolved_at', models.DateTimeField(blank=True, null=True)),
                ('saved_note_id', models.PositiveBigIntegerField(blank=True, null=True)),
                ('exam_result', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                                  to='quizzes.examquestionresult')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('user', 'scope_key'), name='quizzes_mirror_user_scope_uniq')],
                'indexes': [models.Index(fields=['user', 'bug_id'], name='quizzes_mirror_user_bug_idx')],
            },
        ),
    ]

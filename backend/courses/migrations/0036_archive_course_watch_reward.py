from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('courses', '0035_archive_course_activity_elo')]

    operations = [
        migrations.RenameField('course', 'elo_reward', 'historical_elo_reward'),
        migrations.AlterField(
            model_name='course', name='historical_elo_reward',
            field=models.IntegerField(blank=True, editable=False, null=True, verbose_name='历史观看奖励 ELO'),
        ),
    ]

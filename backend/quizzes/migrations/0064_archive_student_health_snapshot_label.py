from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('quizzes', '0063_question_mastery_knowledge_points')]

    operations = [
        migrations.AlterModelOptions(
            name='studenthealthsnapshot',
            options={
                'ordering': ['-snapshot_date'],
                'verbose_name': '历史学情健康快照',
                'verbose_name_plural': '历史学情健康快照',
            },
        ),
    ]

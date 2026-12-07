from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('quizzes', '0064_archive_student_health_snapshot_label')]

    operations = [
        migrations.AlterModelOptions(
            name='prompttemplateversion',
            options={
                'ordering': ['-created_at', '-id'],
                'verbose_name': '历史提示词版本',
                'verbose_name_plural': '历史提示词版本',
            },
        ),
    ]

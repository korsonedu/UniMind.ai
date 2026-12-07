from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('users', '0098_archive_old_dashboard_and_institution_setup')]
    operations = [
        migrations.RenameField(
            model_name='institutioninvite', old_name='is_active', new_name='was_active',
        ),
        migrations.AlterField(
            model_name='institutioninvite', name='was_active',
            field=models.BooleanField(default=False, editable=False, verbose_name='退役前启用'),
        ),
        migrations.AlterModelOptions(
            name='institutioninvite',
            options={'verbose_name': '历史机构邀请链接', 'verbose_name_plural': '历史机构邀请链接',
                     'ordering': ['-created_at']},
        ),
    ]

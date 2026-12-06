from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('users', '0094_remove_archived_focus_fields')]
    operations = [
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.RenameModel(old_name='SSOConfig', new_name='HistoricalSSOConfig'),
            migrations.AlterModelTable(name='historicalssoconfig', table='users_ssoconfig'),
            migrations.AlterModelOptions(name='historicalssoconfig', options={
                'ordering': ['-created_at'],
                'verbose_name': '历史机构 SSO 配置',
                'verbose_name_plural': '历史机构 SSO 配置',
            }),
        ]),
    ]

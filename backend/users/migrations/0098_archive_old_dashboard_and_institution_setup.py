from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('users', '0097_mark_historical_pdf_count')]
    operations = [
        migrations.RenameField(
            model_name='user', old_name='dashboard_config', new_name='historical_dashboard_config',
        ),
        migrations.AlterField(
            model_name='user', name='historical_dashboard_config',
            field=models.JSONField(blank=True, default=dict, editable=False, verbose_name='历史看板配置'),
        ),
        migrations.RenameField(
            model_name='institution', old_name='has_used_bulk_init', new_name='historical_bulk_init',
        ),
        migrations.AlterField(
            model_name='institution', name='historical_bulk_init',
            field=models.BooleanField(default=False, editable=False, verbose_name='历史批量初始化状态'),
        ),
        migrations.AlterField(
            model_name='institution', name='invite_slug',
            field=models.CharField(blank=True, editable=False, max_length=40, null=True, unique=True,
                                   verbose_name='历史机构邀请标识'),
        ),
    ]

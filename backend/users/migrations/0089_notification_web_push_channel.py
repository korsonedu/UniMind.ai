from django.db import migrations, models


def to_web_push(apps, schema_editor):
    config = apps.get_model('users', 'InstitutionNotificationConfig')
    config.objects.using(schema_editor.connection.alias).filter(channel='feishu').update(channel='web_push')


def to_feishu(apps, schema_editor):
    config = apps.get_model('users', 'InstitutionNotificationConfig')
    config.objects.using(schema_editor.connection.alias).filter(channel='web_push').update(channel='feishu')


class Migration(migrations.Migration):
    dependencies = [('users', '0088_native_login_refresh')]

    operations = [
        migrations.RunPython(to_web_push, to_feishu),
        migrations.AlterField(
            model_name='institutionnotificationconfig',
            name='channel',
            field=models.CharField(
                choices=[('email', '邮件与浏览器推送'), ('web_push', '仅浏览器推送')],
                default='email',
                max_length=20,
                verbose_name='通知渠道',
            ),
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('users', '0100_archive_legacy_profile_fields')]

    operations = [
        migrations.RenameField('user', 'elo_score', 'historical_elo_score'),
        migrations.AlterField(
            model_name='user', name='historical_elo_score',
            field=models.IntegerField(blank=True, editable=False, null=True, verbose_name='历史 ELO 分数'),
        ),
        migrations.AlterModelOptions(
            name='activationcode',
            options={'verbose_name': '历史会员激活码', 'verbose_name_plural': '历史会员激活码'},
        ),
        migrations.AlterModelOptions(
            name='systemconfig',
            options={'verbose_name': '历史网校设置', 'verbose_name_plural': '历史网校设置'},
        ),
        migrations.RenameField('achievement', 'is_active', 'was_active'),
        migrations.AlterField(
            model_name='achievement', name='was_active',
            field=models.BooleanField(default=False, editable=False, verbose_name='退役前启用'),
        ),
        migrations.AlterModelOptions(
            name='achievement',
            options={'ordering': ['category', 'threshold'], 'verbose_name': '历史成就定义',
                     'verbose_name_plural': '历史成就定义'},
        ),
        migrations.AlterModelOptions(
            name='userachievement',
            options={'ordering': ['-unlocked_at'], 'verbose_name': '历史用户成就', 'verbose_name_plural': '历史用户成就'},
        ),
        migrations.RenameField('apicredential', 'is_active', 'was_active'),
        migrations.AlterField(
            model_name='apicredential', name='was_active',
            field=models.BooleanField(default=False, editable=False, verbose_name='退役前启用'),
        ),
        migrations.AlterModelOptions(
            name='apicredential',
            options={'ordering': ['-created_at'], 'verbose_name': '历史 API 凭证', 'verbose_name_plural': '历史 API 凭证'},
        ),
    ]

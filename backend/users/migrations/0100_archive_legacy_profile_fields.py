from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('users', '0099_archive_legacy_institution_invite_status')]

    operations = [
        migrations.RenameField('user', 'last_active', 'historical_last_active'),
        migrations.AlterField(
            model_name='user', name='historical_last_active',
            field=models.DateTimeField(blank=True, editable=False, null=True, verbose_name='历史活跃时间'),
        ),
        migrations.RenameField('user', 'verification_code', 'historical_verification_code'),
        migrations.AlterField(
            model_name='user', name='historical_verification_code',
            field=models.CharField(blank=True, editable=False, max_length=128, verbose_name='历史验证码哈希'),
        ),
        migrations.RenameField('user', 'verification_code_sent_at', 'historical_verification_code_sent_at'),
        migrations.AlterField(
            model_name='user', name='historical_verification_code_sent_at',
            field=models.DateTimeField(blank=True, editable=False, null=True, verbose_name='历史验证码发送时间'),
        ),
        migrations.AlterModelTable('userprofile', 'users_userprofile'),
        migrations.RenameModel('UserProfile', 'HistoricalUserProfile'),
        migrations.AlterModelOptions(
            name='historicaluserprofile',
            options={'ordering': ['-id'], 'verbose_name': '历史入学资料', 'verbose_name_plural': '历史入学资料'},
        ),
        migrations.RenameField('institution', 'custom_domain', 'historical_custom_domain'),
        migrations.AlterField(
            model_name='institution', name='historical_custom_domain',
            field=models.CharField(blank=True, editable=False, max_length=200, verbose_name='历史自定义域名'),
        ),
        migrations.RenameField('institution', 'student_scale', 'historical_student_scale'),
        migrations.AlterField(
            model_name='institution', name='historical_student_scale',
            field=models.CharField(
                blank=True, choices=[('1-50', '1-50 人'), ('50-200', '50-200 人'),
                                     ('200-500', '200-500 人'), ('500+', '500+ 人')],
                default='', editable=False, max_length=20, verbose_name='历史学员规模',
            ),
        ),
    ]

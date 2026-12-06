from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('users', '0101_archive_legacy_entitlement_labels_and_elo')]

    operations = [
        migrations.AlterField(
            model_name='historicalfocussettings', name='allow_broadcast',
            field=models.BooleanField(default=True, editable=False, verbose_name='退役前允许广播'),
        ),
        migrations.AlterField(
            model_name='historicalfocussettings', name='show_others_broadcast',
            field=models.BooleanField(default=True, editable=False, verbose_name='退役前显示他人广播'),
        ),
    ]

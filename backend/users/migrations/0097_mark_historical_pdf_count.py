from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('users', '0096_archive_leftover_institution_prices')]
    operations = [
        migrations.AlterField(
            model_name='institutionusagelog',
            name='pdf_export_count',
            field=models.IntegerField(default=0, editable=False, verbose_name='历史模拟考试 PDF 次数'),
        ),
    ]

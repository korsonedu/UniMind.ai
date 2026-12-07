from django.db import migrations


def archive_prices(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass('public.users_institutionproductprice')")
        if cursor.fetchone()[0]:
            cursor.execute('CREATE SCHEMA IF NOT EXISTS unimind_archive')
            cursor.execute('ALTER TABLE public.users_institutionproductprice SET SCHEMA unimind_archive')


def restore_prices(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass('unimind_archive.users_institutionproductprice')")
        if cursor.fetchone()[0]:
            cursor.execute('ALTER TABLE unimind_archive.users_institutionproductprice SET SCHEMA public')


class Migration(migrations.Migration):
    dependencies = [('users', '0095_archive_sso_config')]
    operations = [migrations.RunPython(archive_prices, restore_prices)]

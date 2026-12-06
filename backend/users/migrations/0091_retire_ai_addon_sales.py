from django.db import migrations


def deactivate_products(apps, schema_editor):
    product = apps.get_model('users', 'AIAddonProduct')
    product.objects.using(schema_editor.connection.alias).filter(is_active=True).update(is_active=False)


class Migration(migrations.Migration):
    dependencies = [('users', '0090_unique_push_subscription_endpoint')]
    operations = [migrations.RunPython(deactivate_products, migrations.RunPython.noop)]

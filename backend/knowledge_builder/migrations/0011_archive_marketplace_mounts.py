from django.db import migrations


def archive_marketplace_mounts(apps, schema_editor):
    resource = apps.get_model('knowledge_builder', 'BlockResource')
    resource.objects.using(schema_editor.connection.alias).filter(
        source_kind='marketplace', is_dismissed=False,
    ).update(is_dismissed=True)


class Migration(migrations.Migration):
    dependencies = [('knowledge_builder', '0010_cascade_deleted_source_chunks')]
    operations = [migrations.RunPython(archive_marketplace_mounts, migrations.RunPython.noop)]

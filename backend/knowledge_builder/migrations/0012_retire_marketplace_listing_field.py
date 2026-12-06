from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('knowledge_builder', '0011_archive_marketplace_mounts')]

    operations = [
        migrations.SeparateDatabaseAndState(
            # Keep historical listing IDs in the nullable database column.
            state_operations=[
                migrations.RemoveField(model_name='blockresource', name='marketplace_listing_id'),
            ],
        ),
    ]

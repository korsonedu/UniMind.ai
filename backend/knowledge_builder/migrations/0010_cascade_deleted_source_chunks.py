import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('knowledge_builder', '0009_mother_tree_fields'),
    ]

    operations = [
        migrations.AlterField(
            model_name='sourcealignment',
            name='source_chunk',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.CASCADE,
                related_name='knowledge_alignments', to='ai_assistant.projectsourcechunk',
            ),
        ),
    ]

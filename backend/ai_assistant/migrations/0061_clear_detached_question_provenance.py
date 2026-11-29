from django.db import migrations


def clear_detached_question_provenance(apps, schema_editor):
    items = apps.get_model('ai_assistant', 'ProjectQuestionItem').objects.using(schema_editor.connection.alias)
    items.filter(source__isnull=True).update(
        has_figure=False, figure_image=None, figure_caption='', source_chunk_id=None,
        source_page=None, source_locator='', source_quote='',
    )


class Migration(migrations.Migration):
    dependencies = [
        ('ai_assistant', '0060_remove_projectsource_uniq_workbench_project_ext_key_and_more'),
    ]

    operations = [
        migrations.RunPython(clear_detached_question_provenance, migrations.RunPython.noop),
    ]

from django.db import migrations, models


def deactivate_legacy_assistants(apps, schema_editor):
    bots = apps.get_model('ai_assistant', 'Bot').objects.using(schema_editor.connection.alias)
    bots.exclude(bot_type__in=('planner', 'exam_generator')).filter(is_active=True).update(is_active=False)


class Migration(migrations.Migration):
    dependencies = [('ai_assistant', '0064_initialize_teaching_workbench')]
    operations = [
        migrations.RunPython(deactivate_legacy_assistants, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='bot',
            constraint=models.CheckConstraint(
                condition=models.Q(is_active=False) | models.Q(bot_type__in=('planner', 'exam_generator')),
                name='only_current_bot_types_active',
            ),
        ),
        migrations.RenameModel(old_name='BotVisibility', new_name='HistoricalBotVisibility'),
        migrations.AlterModelOptions(
            name='historicalbotvisibility',
            options={'verbose_name': '历史助教可见性', 'verbose_name_plural': '历史助教可见性'},
        ),
    ]

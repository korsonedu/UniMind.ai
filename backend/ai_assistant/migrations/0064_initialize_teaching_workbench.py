from django.db import migrations


def initialize_workbench(apps, schema_editor):
    Bot = apps.get_model('ai_assistant', 'Bot')
    bots = Bot.objects.using(schema_editor.connection.alias)
    if not bots.filter(bot_type='exam_generator').exists():
        bots.create(name='教研助手', bot_type='exam_generator', system_prompt='', is_active=True)


class Migration(migrations.Migration):
    dependencies = [('ai_assistant', '0063_alter_teachingmechanismactivation_research_run')]
    operations = [migrations.RunPython(initialize_workbench, migrations.RunPython.noop)]

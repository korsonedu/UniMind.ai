from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('notes', '0002_noteaisettings_noteunderstanding')]
    operations = [
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.RenameModel(old_name='AgentNoteBinding', new_name='HistoricalAgentNoteBinding'),
            migrations.AlterModelTable(name='historicalagentnotebinding', table='notes_agentnotebinding'),
        ]),
    ]

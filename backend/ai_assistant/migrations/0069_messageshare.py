import uuid
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('ai_assistant', '0068_conversationproject_local_folder_id')]
    operations = [
        migrations.CreateModel(
            name='MessageShare',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('versions', models.JSONField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('anchor', models.ForeignKey(on_delete=models.CASCADE, to='ai_assistant.aichatmessage')),
            ],
        ),
    ]

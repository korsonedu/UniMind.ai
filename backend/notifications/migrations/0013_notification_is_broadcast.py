from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('notifications', '0012_project_learning_followup')]
    operations = [
        migrations.AddField(
            model_name='notification',
            name='is_broadcast',
            field=models.BooleanField(default=False),
        ),
    ]

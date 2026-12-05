from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('users', '0093_archive_focus_settings')]

    operations = [
        migrations.RemoveField(model_name='user', name='current_task'),
        migrations.RemoveField(model_name='user', name='current_timer_end'),
        migrations.RemoveField(model_name='user', name='today_focused_minutes'),
        migrations.RemoveField(model_name='user', name='today_completed_tasks'),
        migrations.RemoveField(model_name='user', name='allow_broadcast'),
        migrations.RemoveField(model_name='user', name='show_others_broadcast'),
    ]

from itertools import batched

from django.conf import settings
from django.db import migrations, models
from django.db.models import Q


FIELDS = (
    'current_task', 'current_timer_end', 'today_focused_minutes',
    'today_completed_tasks', 'allow_broadcast', 'show_others_broadcast',
)


def archive_settings(apps, schema_editor):
    User = apps.get_model('users', 'User')
    Archive = apps.get_model('users', 'HistoricalFocusSettings')
    database = schema_editor.connection.alias
    rows = User.objects.using(database).filter(
        (Q(current_task__isnull=False) & ~Q(current_task=''))
        | Q(current_timer_end__isnull=False) | ~Q(today_focused_minutes=0)
        | ~Q(today_completed_tasks=[]) | Q(allow_broadcast=False) | Q(show_others_broadcast=False),
    ).values('id', *FIELDS)
    for batch in batched(rows.iterator(chunk_size=500), 500):
        Archive.objects.using(database).bulk_create([
            Archive(user_id=row['id'], **{field: row[field] for field in FIELDS}) for row in batch
        ])


def restore_settings(apps, schema_editor):
    User = apps.get_model('users', 'User')
    Archive = apps.get_model('users', 'HistoricalFocusSettings')
    database = schema_editor.connection.alias
    rows = Archive.objects.using(database).values('user_id', *FIELDS)
    for batch in batched(rows.iterator(chunk_size=500), 500):
        User.objects.using(database).bulk_update([
            User(pk=row['user_id'], **{field: row[field] for field in FIELDS}) for row in batch
        ], FIELDS)


class Migration(migrations.Migration):
    dependencies = [('users', '0092_alter_institution_business_type')]

    operations = [
        migrations.CreateModel(
            name='HistoricalFocusSettings',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('user', models.OneToOneField(on_delete=models.CASCADE, to=settings.AUTH_USER_MODEL)),
                ('current_task', models.CharField(max_length=200, blank=True, null=True)),
                ('current_timer_end', models.DateTimeField(blank=True, null=True)),
                ('today_focused_minutes', models.IntegerField(default=0)),
                ('today_completed_tasks', models.JSONField(default=list, blank=True)),
                ('allow_broadcast', models.BooleanField(default=True)),
                ('show_others_broadcast', models.BooleanField(default=True)),
            ],
            options={'verbose_name': '历史专注设置', 'verbose_name_plural': '历史专注设置'},
        ),
        migrations.RunPython(archive_settings, restore_settings),
    ]

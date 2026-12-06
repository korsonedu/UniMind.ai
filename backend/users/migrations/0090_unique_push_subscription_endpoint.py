from django.db import migrations, models
from django.db.models import Count


def remove_ambiguous_subscriptions(apps, schema_editor):
    subscription = apps.get_model('users', 'PushSubscription')
    subscriptions = subscription.objects.using(schema_editor.connection.alias)
    duplicates = subscriptions.values('endpoint').annotate(owners=Count('pk')).filter(owners__gt=1)
    subscriptions.filter(endpoint__in=duplicates.values('endpoint')).delete()


class Migration(migrations.Migration):
    dependencies = [('users', '0089_notification_web_push_channel')]

    operations = [
        migrations.RunPython(remove_ambiguous_subscriptions, migrations.RunPython.noop),
        migrations.AlterUniqueTogether(name='pushsubscription', unique_together=set()),
        migrations.AlterField(
            model_name='pushsubscription',
            name='endpoint',
            field=models.TextField(unique=True, verbose_name='Push Endpoint'),
        ),
    ]

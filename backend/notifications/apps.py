from django.apps import AppConfig


class NotificationsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'notifications'
    verbose_name = '站内通知'

    def ready(self):
        from django.db.models.signals import post_save
        from django.dispatch import receiver
        from notifications.models import Notification

        @receiver(post_save, sender=Notification)
        def _on_notification(sender, instance, created, **kwargs):
            if created and instance.ntype == 'system':
                from notifications.tasks_reminder import enqueue_notification_email
                enqueue_notification_email(instance.pk, using=kwargs['using'])

from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver


@receiver(post_delete, sender='interviews.ResumeRecord')
def remove_unreferenced_resume_file(sender, instance, using, **kwargs):
    from school_system.media_serve import _is_valid_media_path

    attachment = instance.original_file
    if not attachment or not attachment.name.startswith('resumes/') or not _is_valid_media_path(attachment.name):
        return

    def remove_file():
        if not sender.objects.using(using).filter(original_file=attachment.name).exists():
            attachment.storage.delete(attachment.name)

    transaction.on_commit(remove_file, using=using, robust=True)

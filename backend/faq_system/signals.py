import logging
from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

logger = logging.getLogger(__name__)


@receiver(post_delete, sender='faq_system.Question')
def _on_question_deleted(sender, instance, using, **kwargs):
    """答疑记录删除后清理不再被其他记录引用的附件。"""
    attachment = instance.attachment
    if not attachment:
        return
    from school_system.media_serve import _is_valid_media_path

    name = attachment.name
    if not name.startswith('qa_attachments/') or not _is_valid_media_path(name):
        return

    def remove_attachment():
        if not sender.objects.using(using).filter(attachment=name).exists():
            attachment.storage.delete(name)

    transaction.on_commit(remove_attachment, using=using, robust=True)
    if not instance.institution_id:
        return
    try:
        size = attachment.size or 0
    except Exception:
        size = 0
    if size > 0:
        from users.quota import remove_storage_usage
        remove_storage_usage(instance.institution, size)
        logger.info("Question %s deleted, reduced institution %s storage usage by %d bytes", instance.pk,
                    instance.institution_id, size)

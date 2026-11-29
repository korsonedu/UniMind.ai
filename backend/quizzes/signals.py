"""
知识图边自动维护信号。

监听 KnowledgePoint (level='kp') 的变更：
- 新增 KP → 自动生成父子边 + 兄弟边
- 移动 KP（parent 变更）→ 删旧边、建新边、修复旧兄弟群
- 删除 KP → CASCADE 自动删边，无需处理

变更为 SEC/CH/SUB 层级时不触发（它们不参与边生成）。
"""
from django.core.exceptions import ValidationError
from django.db.models.signals import m2m_changed, pre_save, post_save, post_delete
from django.dispatch import receiver
from quizzes.models import KnowledgePoint, Question
from quizzes.services.knowledge_edge_sync import sync_kp_neighborhood


@receiver(m2m_changed, sender=Question.secondary_knowledge_points.through)
def validate_secondary_knowledge_point_institution(sender, instance, action, model, pk_set, using, **kwargs):
    if action != 'pre_add' or not pk_set:
        return
    institution_id = type(instance).objects.using(using).values_list('institution_id', flat=True).get(pk=instance.pk)
    if model.objects.using(using).filter(pk__in=pk_set).exclude(institution_id=institution_id).exists():
        raise ValidationError('次要知识点必须与题目属于同一教学机构。')


@receiver(pre_save, sender=KnowledgePoint)
def capture_old_parent(sender, instance, **kwargs):
    """保存前记录旧 parent_id，供 post_save 做 diff。"""
    if instance.level != 'kp':
        return
    if instance.pk:
        try:
            old = KnowledgePoint.objects.get(pk=instance.pk)
            instance._old_parent_id = old.parent_id
        except KnowledgePoint.DoesNotExist:
            instance._old_parent_id = None
    else:
        instance._old_parent_id = None


@receiver(post_save, sender=KnowledgePoint)
def on_kp_saved(sender, instance, created, **kwargs):
    """KP 保存后增量同步边。"""
    if instance.level != 'kp':
        return
    old_parent_id = getattr(instance, '_old_parent_id', None)
    sync_kp_neighborhood(instance, old_parent_id=old_parent_id)


@receiver(post_delete, sender=KnowledgePoint)
def on_kp_deleted(sender, instance, **kwargs):
    """树边随知识点级联删除，提交后清除邻接缓存。"""
    from django.db import transaction
    from quizzes.services.memorix_scheduler import invalidate_adjacency_cache
    transaction.on_commit(invalidate_adjacency_cache)

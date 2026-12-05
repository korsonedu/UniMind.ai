from django.db import transaction
from django.db.models import F


def workspace_video_size(course):
    """Measure the video counted by Workspace. An unreadable file has unknown size."""
    if not course.video_file:
        return 0
    try:
        return course.video_file.size
    except Exception:
        return None


def remove_storage_usage(institution, file_size: int):
    """原子递减机构存储用量（不降到负数）。"""
    if institution is None or file_size <= 0:
        return
    from users.models import Institution
    with transaction.atomic():
        inst = Institution.objects.select_for_update().filter(pk=institution.pk).first()
        if inst:
            inst.storage_used_bytes = max(0, inst.storage_used_bytes - file_size)
            inst.save(update_fields=['storage_used_bytes'])


def add_storage_usage(institution, file_size: int):
    """记录实际存储用量。"""
    if institution is None or file_size <= 0:
        return
    from users.models import Institution
    Institution.objects.filter(pk=institution.pk).update(
        storage_used_bytes=F('storage_used_bytes') + file_size
    )

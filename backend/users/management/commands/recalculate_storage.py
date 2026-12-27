"""校准所有机构的 storage_used_bytes。

用法：python manage.py recalculate_storage [--dry-run]
"""

from django.core.management.base import BaseCommand
from users.models import Institution
from users.models_workspace import WorkspaceCourse
from users.quota import workspace_video_size


class Command(BaseCommand):
    help = "重新计算机构存储用量和 Workspace 视频大小"

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='仅显示差异，不写入')

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        institutions = Institution.objects.all()

        for inst in institutions:
            actual = self._calc_storage(inst)
            if actual is None:
                self.stderr.write(f'  {inst.name}: skipped; kept {inst.storage_used_bytes} bytes')
                continue
            diff = actual - inst.storage_used_bytes
            if diff != 0:
                sign = '+' if diff > 0 else ''
                self.stdout.write(
                    f"  {inst.name}: {inst.storage_used_bytes} -> {actual} ({sign}{diff} bytes)"
                )
                if not dry_run:
                    updated = institutions.filter(pk=inst.pk, storage_used_bytes=inst.storage_used_bytes).update(
                        storage_used_bytes=actual,
                    )
                    if not updated:
                        self.stderr.write(f'  {inst.name}: skipped; storage usage changed during calibration')
            else:
                self.stdout.write(f"  {inst.name}: {inst.storage_used_bytes} (unchanged)")

        self.stdout.write(self.style.SUCCESS(
            f"{'[DRY RUN] ' if dry_run else ''}Done. {institutions.count()} institutions processed."
        ))
        for link in WorkspaceCourse.objects.select_related('course').iterator():
            size = workspace_video_size(link.course)
            if size is None:
                self.stderr.write(f'Workspace course {link.pk}: video size unavailable; kept {link.size_bytes} bytes')
            elif size != link.size_bytes:
                self.stdout.write(f'Workspace course {link.pk}: {link.size_bytes} -> {size} bytes')
                if not dry_run:
                    WorkspaceCourse.objects.filter(pk=link.pk, size_bytes=link.size_bytes,
                        course__video_file=link.course.video_file.name).update(size_bytes=size)

    def _calc_storage(self, inst) -> int | None:
        """只有全部文件均可计量时才校准旧机构台账。"""
        from courses.models import Album, Course, StartupMaterial
        from articles.models import Article
        from faq_system.models import Question

        total = 0

        for model, fields in (
            (Course, ('video_file', 'cover_image', 'courseware', 'reference_materials')),
            (Album, ('cover_image',)),
            (StartupMaterial, ('file',)),
            (Article, ('cover_image',)),
            (Question, ('attachment',)),
        ):
            for record in model.objects.filter(institution=inst).only(*fields).iterator():
                for field in fields:
                    file = getattr(record, field)
                    if file:
                        try:
                            total += file.size or 0
                        except Exception:
                            self.stderr.write(f'  {model._meta.label} #{record.pk}: {field} size unavailable')
                            return None

        return total

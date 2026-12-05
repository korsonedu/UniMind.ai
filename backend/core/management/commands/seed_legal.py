"""
将内置法律文档写入数据库。

Usage:
    python manage.py seed_legal
    python manage.py seed_legal --force   # 即使内置版本已存在也重新写入
"""
from datetime import date

from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import LegalDocument
from core.views import _LEGAL_FALLBACK


class Command(BaseCommand):
    help = '将内置版本的用户协议与隐私政策写入数据库'

    def add_arguments(self, parser):
        parser.add_argument(
            '--force', action='store_true',
            help='即使内置版本已存在也重新写入',
        )

    @transaction.atomic
    def handle(self, *args, **options):
        force = options['force']

        for doc_type, doc in _LEGAL_FALLBACK.items():
            version, title = doc['version'], doc['title']
            documents = LegalDocument.objects.filter(doc_type=doc_type)
            existing = documents.filter(version=version).first()
            effective = existing.effective_date if existing else date.fromisoformat(doc['effective_date'])
            if documents.filter(is_active=True, effective_date__gt=effective).exists():
                self.stdout.write(self.style.WARNING(f'{title}已有较新的生效版本，跳过'))
                continue
            if existing and not force:
                self.stdout.write(self.style.WARNING(
                    f'{title} v{version} 已存在，跳过（使用 --force 强制覆盖）',
                ))
                continue

            old_count = documents.filter(is_active=True).exclude(version=version).update(is_active=False)

            obj, created = LegalDocument.objects.update_or_create(
                doc_type=doc_type, version=version,
                defaults={
                    'title': title,
                    'content': doc['content'],
                    'is_active': True,
                    'effective_date': effective,
                },
            )

            action = '创建' if created else '更新'
            self.stdout.write(self.style.SUCCESS(
                f'{action} {title} v{version}（失效旧文档 {old_count} 条）',
            ))

        self.stdout.write(self.style.SUCCESS('完成'))

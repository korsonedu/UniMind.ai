from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from ai_assistant.models import PendingConversationTitle, PendingMemoryExtraction


class Command(BaseCommand):
    help = '核对失败原因后，将指定标题或记忆任务交回定时调度。'

    def add_arguments(self, parser):
        parser.add_argument('kind', choices=['title', 'memory'])
        parser.add_argument('job_id', type=int)

    def handle(self, kind, job_id, **options):
        model = PendingConversationTitle if kind == 'title' else PendingMemoryExtraction
        changed = model.objects.filter(pk=job_id, attempts__gte=3).update(
            attempts=0, last_error='', dispatch_after=timezone.now(), running_until=None)
        if not changed:
            raise CommandError('找不到达到重试上限的任务。')
        self.stdout.write(f'{kind} {job_id} 已恢复调度。')

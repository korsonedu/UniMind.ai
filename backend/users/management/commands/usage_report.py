import ast
import csv
from collections import Counter, defaultdict
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from users.models import AIUsageReservation


class Command(BaseCommand):
    help = '请求按创建日、外发按日志发生日对账。--log 指定覆盖该期间的 ai.obs 日志，可重复。--bill 接收供应商汇总 CSV（model,prompt_tokens,completion_tokens）。'

    def add_arguments(self, parser):
        parser.add_argument('start', type=date.fromisoformat)
        parser.add_argument('end', type=date.fromisoformat)
        parser.add_argument('--log', action='append', default=[])
        parser.add_argument('--bill')

    def handle(self, start, end, log, bill, **options):
        if start > end:
            raise CommandError('起始日须早于或等于截止日。')
        requests, totals, models = {}, defaultdict(Counter), defaultdict(Counter)
        records = AIUsageReservation.objects.filter(created_at__date__range=(start, end))
        for rid, workspace, status, platform in records.values_list(
                'request_id', 'workspace_id', 'status', 'uses_platform_quota').iterator():
            scope = workspace or '个人'
            key = str(rid)
            requests[key] = scope if key not in requests else None
            row = totals[scope, '平台' if platform else '个人算力', '请求']
            row['requests'] += 1
            row[status] += 1
            row['quota'] += int(platform and status == 'succeeded')

        tokens = ('prompt_tokens', 'completion_tokens', 'cached_tokens', 'cache_miss_tokens')
        unmatched = 0
        for path in log:
            with open(path, encoding='utf-8') as stream:
                for line in stream:
                    if 'ai.obs operation=' not in line or ' meta=' not in line:
                        continue
                    try:
                        data = ast.literal_eval(line.partition(' meta=')[2].strip())
                    except (ValueError, SyntaxError):
                        unmatched += 1
                        continue
                    if not isinstance(data, dict):
                        unmatched += 1
                        continue
                    observed = data.get('observed_on')
                    days = data.get('outbound_days', '').split(',') if data.get('outbound_days') else []
                    in_range = sum(start.isoformat() <= day <= end.isoformat() for day in days)
                    if days and not in_range:
                        continue
                    if not days and observed and not start.isoformat() <= observed <= end.isoformat():
                        continue
                    key = data.get('request_id')
                    if observed and key and key not in requests:
                        from uuid import UUID
                        try:
                            rid = UUID(str(key))
                        except ValueError:
                            unmatched += 1
                            continue
                        matches = list(AIUsageReservation.objects.filter(request_id=rid).values_list(
                            'workspace_id', flat=True)[:2])
                        requests[key] = (matches[0] or '个人') if len(matches) == 1 else None
                    scope = requests.get(key)
                    if not scope:
                        unmatched += 1
                        continue
                    source, model = data.get('credential_source'), data.get('model')
                    if not model:
                        continue
                    row = totals[scope, source, model]
                    if 'outbound_requests' in data:
                        row['calls'] += in_range if days else int(data['outbound_requests'])
                    elif 'attempts' in data:
                        row['unknown'] += 1
                    # Only the last outbound request can supply this attempt's response usage.
                    if days and not start.isoformat() <= days[-1] <= end.isoformat():
                        continue
                    for field in tokens:
                        if str(data.get(field)).isdigit():
                            row[field] += int(data[field])
                            if source == 'platform':
                                models[model][field] += int(data[field])

        writer = csv.writer(self.stdout, lineterminator='\n')
        writer.writerow(['空间', '算力', '口径或模型', '总请求', '成功使用', '处理中', '释放', '模型外发',
                         '旧日志未知调用数的记录', '输入', '输出', '命中缓存', '未命中缓存', '平台额度记账次数'])
        for key, row in totals.items():
            writer.writerow([*key, *[row.get(k) for k in ('requests', 'succeeded', 'pending', 'released',
                                                          'calls', 'unknown', *tokens, 'quota')]])
        self.stderr.write(f'范围外、无法解析或未关联的日志 {unmatched} 条。空值表示缺少记录。')
        if bill:
            writer.writerow(['供应商模型', '平台已关联输入减账单输入', '平台已关联输出减账单输出'])
            with open(bill, encoding='utf-8-sig') as stream:
                for item in csv.DictReader(stream):
                    counted = models[item['model']]
                    writer.writerow([item['model'], *[counted[k] - int(item[k]) if k in counted else None
                                                     for k in tokens[:2]]])

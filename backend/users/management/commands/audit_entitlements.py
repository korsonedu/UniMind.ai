import json
from collections import defaultdict

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import SecurityAuditLog
from payments.models import Order
from users.models import CourseStudentStatus, LearningGrant, UserAccessProfile, Workspace


class Command(BaseCommand):
    help = '只读核对历史权益。仅输出例外、人工授权和待复核项，不修改订单或权限。'

    def handle(self, **options):
        now = timezone.now()
        actions = defaultdict(list)
        for log in SecurityAuditLog.objects.filter(event_type='admin_action', detail__contains='directus').iterator():
            try:
                data = json.loads(log.detail)
            except ValueError:
                continue
            if isinstance(data, dict) and data.get('channel') == 'directus':
                actions[data.get('operation'), data.get('target')].append(log.pk)

        def report(kind, pk, user, issue, operation=''):
            references = actions[operation, pk] + actions['students.status.save', user] + actions['students.access.save', user]
            self.stdout.write(f'{kind} {pk} 账号 {user} {issue} 管理日志 {sorted(set(references))}')

        from users.models import User
        for pk in User.objects.filter(email_verified=False, password__startswith='!', is_active=True,
                                      workspace_learner__isnull=True).exclude(email='').values_list('pk', flat=True):
            report('账号', pk, pk, '旧账号原邮箱待补验，未设置密码')
        orders = Order.objects.select_related('user', 'learning_grant', 'ai_addon_grant')
        from users.learning import is_course_student
        from users.feature_access import learning_features
        for order in orders.prefetch_related('transactions').iterator(chunk_size=200):
            states = {item.status for item in order.transactions.all()}
            if ('success' in states and order.status not in ('paid', 'refunded')) or (
                    'refund' in states and order.status != 'refunded'):
                report('订单', order.pk, order.user_id, '收款或退款流水与订单状态不一致，请人工核对')
            addon = order.plan == 'ai_addon'
            grant = getattr(order, 'ai_addon_grant' if addon else 'learning_grant', None)
            if not grant:
                if order.status == 'paid':
                    reason = '缺少对应授权' if addon or order.product_id else '旧会员订单，核对会员期限及合同'
                    report('订单', order.pk, order.user_id, reason)
                continue
            product = order.ai_addon_product_id if addon else order.product_id
            current = grant.starts_at <= now < grant.expires_at and not getattr(grant, 'revoked', False)
            if grant.user_id != order.user_id or grant.product_id != product or (
                    order.entitlement_snapshot and grant.snapshot != order.entitlement_snapshot):
                report('订单', order.pk, order.user_id, '授权对象、产品或快照不一致')
            if order.status != 'paid' and current:
                report('订单', order.pk, order.user_id, '非已付订单仍在授权期内')
            if order.status == 'paid' and (getattr(grant, 'revoked', False) or not order.user.is_active):
                report('授权', grant.pk, order.user_id, f'订单 {order.pk} 已付，授权撤销或账号停用', 'grants.revoke')
            if not addon and current and order.status == 'paid':
                features = learning_features(order.user)
                if not is_course_student(order.user) or 'quiz.exam' not in features:
                    reason = '学员身份或批次未生效' if not is_course_student(order.user) else '习题训练被限制'
                    report('授权', grant.pk, order.user_id, f'订单 {order.pk} 已付，{reason}', 'grants.revoke')
            if addon and grant.used_calls > grant.ai_calls:
                report('加量包', grant.pk, order.user_id, '使用量超出包额度')
        for grant in LearningGrant.objects.filter(order__isnull=True).iterator():
            report('授权', grant.pk, grant.user_id, f'{grant.source} 撤销={grant.revoked} 截止={grant.expires_at}', 'grants.revoke')
        for row in CourseStudentStatus.objects.filter(is_course_student=True).select_related('cohort').iterator():
            if not row.cohort or row.cohort.state != 'active':
                report('批次', row.cohort_id, row.user_id, '学员标记开启，批次缺失或未生效', 'cohorts.save')
        for profile in UserAccessProfile.objects.exclude(blocked_permissions=[]).iterator():
            if {'full.report', 'quiz.exam'}.intersection(profile.blocked_permissions):
                report('权限', profile.pk, profile.user_id, '核对历史禁用是否出于管理员意愿')
        for org in Workspace.objects.exclude(pk__in=Workspace.objects.filter(memberships__role='admin',
                memberships__user__is_active=True, memberships__is_active=True)).iterator():
            self.stdout.write(f'机构 {org.pk} 待接管')

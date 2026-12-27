from datetime import date
import json

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from users.permissions import is_platform_admin
from users.models_workspace import Workspace, WorkspaceEnrollment
from users.workspaces.access import occupied_seats
from users.workspaces.views import audit


class Command(BaseCommand):
    help = '查看指定机构的合同、授权编号和待接管状态。核实合同或交接后用 --apply 生效。'

    def add_arguments(self, parser):
        parser.add_argument('workspace', type=int)
        parser.add_argument('--ends-on', type=date.fromisoformat)
        parser.add_argument('--max-students', type=int)
        parser.add_argument('--enrollment', action='append', type=int, default=[])
        parser.add_argument('--admin', help='已核实的接管账号用户名')
        parser.add_argument('--operator', help='执行交接或续约的平台管理员用户名')
        parser.add_argument('--apply', action='store_true')

    @transaction.atomic
    def handle(self, workspace, ends_on, max_students, enrollment, admin, apply, **options):
        org = Workspace.objects.select_for_update().get(pk=workspace)
        admins = org.memberships.filter(role='admin', is_active=True, user__is_active=True)
        end = ends_on or org.service_ends_on
        limit = org.max_students if max_students is None else max_students
        self.stdout.write(f'{org.pk} {org} 期限 {org.service_ends_on} → {end} 名额 {org.max_students} → {limit}')
        if not admins.exists():
            self.stdout.write('等待平台接管')
        grants = WorkspaceEnrollment.objects.filter(membership__workspace=org).select_related('membership')
        if enrollment:
            grants = grants.filter(pk__in=enrollment)
            if grants.count() != len(set(enrollment)) or not ends_on:
                raise CommandError('请指定本机构授权编号及续期日期。')
        for grant in grants:
            self.stdout.write(f'授权 {grant.pk} 账号 {grant.membership.user_id} 到期 {grant.service_ends_on}')
        if not apply:
            return
        operator = get_user_model().objects.filter(username=options['operator']).first()
        if not is_platform_admin(operator):
            raise CommandError('请用 --operator 记录执行操作的平台管理员。')
        if admin:
            if admins.exists():
                raise CommandError('仍有可用管理员。')
            user = get_user_model().objects.get(username=admin, is_active=True, workspace_learner__isnull=True)
            org.memberships.update_or_create(user=user, defaults={'role': 'admin', 'is_active': True, 'is_current': False})
            audit(operator, org, 'workspace.handover.accept', str(user.pk))
        if ends_on or max_students is not None:
            if end < max(timezone.localdate(), org.service_ends_on) or limit < 1:
                raise CommandError('续约不能缩短期限，名额必须为正数。')
            changes = {}
            if end != org.service_ends_on:
                changes['service_ends_on'] = [org.service_ends_on, end]
            if limit != org.max_students:
                changes['max_students'] = [org.max_students, limit]
            if enrollment:
                extended = grants.select_for_update().filter(service_ends_on__lt=end)
                for row in extended:
                    changes[f'enrollment.{row.pk}'] = [row.service_ends_on, end]
                extended.update(service_ends_on=end)
            if not changes:
                return
            if occupied_seats(org).count() > limit:
                raise CommandError('有效学生人数超过续约名额。')
            audit(operator, org, 'workspace.renew', json.dumps(changes, default=str))
            org.service_ends_on, org.max_students = end, limit
            org.save(update_fields=['service_ends_on', 'max_students'])

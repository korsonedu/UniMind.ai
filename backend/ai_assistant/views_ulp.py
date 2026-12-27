"""Project teaching pilot. Only submitted institution work enters the workspace queue."""
from django.db import transaction
from django.db.models import CharField, Exists, OuterRef, Value
from django.db.models.functions import Cast, Concat
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from users.feature_access import has_learning_feature
from users.permissions import IsMember
from users.workspaces.access import membership_for
from .models import ConversationProject, ProjectLearningEvent
from .services.decision.ulp import POLICY, last_teaching_turn, next_activity
from .services.facts.ulp import check_answers, write_event
from .services.state.project_state import LearningConflict
from .services.state.ulp import MATERIALS, UNIT, read_unit, records, readable_chunks, reading_unit, teaching_state


class ActivityInput(serializers.Serializer):
    unit = serializers.CharField(max_length=160)
    chunk = serializers.IntegerField(min_value=1, allow_null=True, default=None)
    material = serializers.IntegerField(min_value=0, max_value=len(MATERIALS) - 1)
    revision = serializers.IntegerField(min_value=0)
    action = serializers.ChoiceField(choices=['draft', 'help', 'seal', 'submit'])
    support = serializers.ChoiceField(choices=['hint', 'example', 'reference'], required=False)
    reference = serializers.IntegerField(min_value=0, required=False)
    report = serializers.CharField(max_length=6000, allow_blank=True, default='')
    answers = serializers.ListField(child=serializers.CharField(max_length=600, allow_blank=True),
                                    max_length=8, default=list)
    self_reported = serializers.ChoiceField(choices=['independent', 'assisted', 'unknown'], default='unknown')


def project_for(request, pk, *, lock=False):
    if not has_learning_feature(request.user, 'quiz.exam'):
        raise PermissionDenied('当前账号未开通练习。')
    projects = ConversationProject.objects
    if lock:
        projects = projects.select_for_update()
    return get_object_or_404(projects, pk=pk, user=request.user)


def selected_unit(project, member, chunk_id):
    if chunk_id is None:
        return UNIT
    if member:
        raise PermissionDenied('请在个人空间使用项目原文。')
    chunk = get_object_or_404(readable_chunks(project).select_related('source'), pk=chunk_id)
    return reading_unit(chunk)


def present(project, index, member, unit, chunk_id):
    state = read_unit(project, index, unit)
    item = unit['materials'][index]
    state['chunk'] = chunk_id
    state['sources'] = [] if member else [
        {'id': pk, 'title': f'{title} · {label}'} for pk, title, label in
        readable_chunks(project).values_list('pk', 'source__title', 'locator_label')
    ]
    if state['attempts']:
        last = state['attempts'][-1]
        state['rubric'] = unit['rubric']
        state['reflection'] = item['reflection']
        state['next'] = next_activity(last['checks'], last['assisted'], last['review'], alternative=item['alternative'])
    return Response(state)


class UnitView(APIView):
    permission_classes = [IsMember]

    def get(self, request, pk):
        project = project_for(request, pk)
        member = membership_for(request.user)
        chunk_id = serializers.IntegerField(min_value=1, allow_null=True).run_validation(request.query_params.get('chunk'))
        unit = selected_unit(project, member, chunk_id)
        index = request.query_params.get('material')
        if index is None:
            index = records(project, unit).values_list('content__material', flat=True).last() or 0
        index = serializers.IntegerField(min_value=0, max_value=len(MATERIALS) - 1).run_validation(index)
        return present(project, index, member, unit, chunk_id)

    @transaction.atomic
    def post(self, request, pk):
        payload = ActivityInput(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        project = project_for(request, pk, lock=True)
        member = membership_for(request.user)
        index = data['material']
        unit = selected_unit(project, member, data['chunk'])
        if unit['version'] != data['unit']:
            raise LearningConflict('材料已更新，请重新读取后再作答。')
        state = read_unit(project, index, unit)
        if state['revision'] != data['revision']:
            raise LearningConflict('已有更新，请重新载入本单元。')
        action = data['action']
        item = unit['materials'][index]
        entry = {k: data[k] for k in ('unit', 'material', 'revision', 'action')}
        entry['policy_version'] = POLICY
        entry['chunk'] = data['chunk']
        report = data['report']
        if state['sealed'] and report != state['sealed']:
            raise ValidationError('已提交的初稿不能覆盖。')
        entry.update(report=report, answers=data['answers'])
        if action == 'help':
            support = data.get('support')
            if not support or support in state['support']:
                raise ValidationError('请选择尚未查看的帮助。')
            if support == 'reference':
                source = data.get('reference')
                if source is None or source >= index:
                    raise ValidationError('仅能回看已完成的材料。')
                entry.update(support=support, reference=source, issued=f"已请求回看《{MATERIALS[source]['title']}》的作答与反馈。")
            else:
                entry.update(support=support, issued=item[support])
        else:
            if not report and action != 'draft':
                raise ValidationError('请先写下你的判断。')
            if action == 'seal':
                if not state['report_first']:
                    raise ValidationError('当前无需单独提交初稿。')
                entry['answers'] = []
            if action == 'submit':
                if state['report_first']:
                    raise ValidationError('请先提交初稿。')
                if member and member.role == 'student':
                    entry['workspace_id'] = member.workspace_id
                if item['rows']:
                    for value in data['answers']:
                        serializers.DecimalField(max_digits=12, decimal_places=4).run_validation(value)
                checks = check_answers(item, data['answers'])
                prior = state['attempts']
                assisted = bool(state['support'] or prior or data['self_reported'] == 'assisted')
                if not assisted and data['self_reported'] == 'unknown':
                    assisted = None
                entry.update(checks=checks, assisted=assisted, self_reported=data['self_reported'],
                    support=state['support'], previous=prior[-1]['id'] if prior else None,
                    decision=next_activity(checks, assisted))
        write_event(project, 'ulp_activity', entry)
        return present(project, index, member, unit, data['chunk'])


class ReviewInput(serializers.Serializer):
    attempt = serializers.IntegerField(min_value=1)
    evidence = serializers.ChoiceField(choices=['pass', 'revise', 'measure', 'causality'])
    decision = serializers.ChoiceField(choices=['pass', 'revise', 'pending'])
    quote = serializers.CharField(max_length=600, allow_blank=True, default='')
    note = serializers.CharField(max_length=1200)


def reviewing_member(user):
    member = membership_for(user)
    if not member or member.role not in ('admin', 'teacher'):
        raise PermissionDenied('请在有评审权限的机构空间内操作。')
    return member


def pending_reviews(member):
    reviewed = ProjectLearningEvent.objects.filter(kind='ulp_review', project_id=OuterRef('project_id'),
        request_key=Concat(Value('ulp-review:'), Cast(OuterRef('pk'), CharField())))
    return ProjectLearningEvent.objects.filter(kind='ulp_activity', content__unit=UNIT['version'],
        content__action='submit', content__workspace_id=member.workspace_id,
        project__user__workspace_learner__workspace_id=member.workspace_id,
        project__user__workspace_learner__account__workspace_memberships__workspace_id=member.workspace_id,
        project__user__workspace_learner__account__workspace_memberships__is_active=True,
        project__user__workspace_learner__account__is_active=True, project__user__is_active=True
    ).exclude(Exists(reviewed)).select_related('project__user__workspace_learner__account').order_by('pk')


class ReviewView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        member = reviewing_member(request.user)
        items = []
        rows = pending_reviews(member)
        queue = request.query_params.get('queue')
        if queue in ('new', 'later'):
            deferred = ProjectLearningEvent.objects.filter(project_id=OuterRef('project_id'),
                request_key=Concat(Value('ulp-partial:'), Cast(OuterRef('pk'), CharField())))
            rows = rows.filter(Exists(deferred) if queue == 'later' else ~Exists(deferred))
        after = request.query_params.get('after', '')
        if after.isascii() and after.isdigit() and len(after) <= 18:
            rows = rows.filter(pk__gt=int(after))
        page = list(rows[:51])
        events = page[:50]
        partial = ProjectLearningEvent.objects.in_bulk(
            [f'ulp-partial:{event.pk}' for event in events], field_name='request_key')
        for event in events:
            owner = event.project.user.workspace_learner.account
            data = event.content
            earlier = partial.get(f'ulp-partial:{event.pk}')
            items.append({'id': event.pk, 'student': owner.nickname or owner.username, 'at': event.created_at,
                'earlier': earlier and {k: earlier.content[k] for k in ('evidence', 'note', 'quote')},
                'material': MATERIALS[data['material']], 'report': data['report'], 'answers': data['answers'],
                'checks': data['checks'], 'assisted': data['assisted'], 'support': data['support']})
        return Response({'items': items, 'rubric': UNIT['rubric'], 'next': events[-1].pk if len(page) > 50 else None})

    @transaction.atomic
    def post(self, request):
        member = reviewing_member(request.user)
        payload = ReviewInput(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        rows = pending_reviews(member)
        event = get_object_or_404(rows.select_for_update(), pk=data['attempt'])
        if data['quote'] and data['quote'] not in event.content['report']:
            raise ValidationError('请从本版原稿中原样引用批注内容。')
        partial = ProjectLearningEvent.objects.filter(request_key=f'ulp-partial:{event.pk}').first()
        if partial and (data['decision'] == 'pending' or data['evidence'] != partial.content['evidence']):
            raise LearningConflict('该版证据已评审，请刷新并补评决策建议。')
        key = f'ulp-review:{event.pk}'
        if ProjectLearningEvent.objects.filter(request_key=key).exists():
            raise LearningConflict()
        if data['decision'] == 'pending':
            key = f'ulp-partial:{event.pk}'
        item = MATERIALS[event.content['material']]
        decision = next_activity(event.content['checks'], event.content['assisted'], data, alternative=item['alternative'])
        write_event(event.project, 'ulp_review', {**data, 'unit': UNIT['version'],
            'reviewer_id': member.pk, 'workspace_id': member.workspace_id, 'policy_version': POLICY,
            'next': decision}, request_key=key)
        return Response({'attempt': event.pk})


class TurnInput(serializers.Serializer):
    bot_id = serializers.IntegerField(required=False, min_value=1)
    unit = serializers.CharField(max_length=160)
    revision = serializers.IntegerField(min_value=0)
    block = serializers.IntegerField(min_value=1)
    intent = serializers.ChoiceField(choices=['open', 'show', 'try', 'reply'])
    text = serializers.CharField(allow_blank=True, default='')


def teaching_page(state, block_id=None):
    history = state['history']
    last = history[-1]['turn'] if history else None
    if block_id is None:
        block_id = last['block'] if last and last['block'] in state['blocks'] else state['suggested']
    if block_id not in state['blocks']:
        raise ValidationError('这个知识块还没有准备好。')
    block = state['blocks'][block_id]
    def visible(row):
        return {k: v for k, v in row.items() if k not in ('criterion', 'retention_goal', 'recheck_of')}

    turn = visible(last) if last and last['block'] == block_id else None

    verifying = turn and last_teaching_turn(state)['module'] == 'verify'

    def links(direction):
        return [{'id': i, 'title': state['blocks'][i]['title']} for i in block[direction]]

    return Response({'unit': state['unit'], 'revision': state['revision'], 'turn': turn, 'block': block_id,
                     'parents': links('parents'), 'children': links('children'),
                     'source': block['source'] if turn and not verifying else None,
                     'history': [] if verifying else [
                         {'text': h['text'], 'turn': visible(h['turn'])} for h in history]})


class TeachingView(APIView):
    permission_classes = [IsMember]

    def get(self, request, pk, build_id):
        project = get_object_or_404(ConversationProject, pk=pk, user=request.user)
        block = serializers.IntegerField(min_value=1, allow_null=True).run_validation(request.query_params.get('block'))
        return teaching_page(teaching_state(project, build_id), block)

    def post(self, request, pk, build_id):
        from users.learning import confirm_ai_call, release_ai_call, reserve_ai_call
        from .services.runtime.ulp_teach import commit_teaching, connect_history, plan_teaching
        submitted_at = timezone.now()
        payload = TurnInput(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        bot_id = data.pop('bot_id', None)
        block, intent, text = (data[k] for k in ('block', 'intent', 'text'))
        if bool(text) != (intent == 'reply'):
            raise ValidationError('请在回复时填写你的想法。')

        def load(lock=False):
            projects = ConversationProject.objects
            project = get_object_or_404(projects.select_for_update() if lock else projects, pk=pk, user=request.user)
            state = teaching_state(project, build_id)
            if state['unit'] != data['unit'] or state['revision'] != data['revision'] or block not in state['blocks']:
                raise LearningConflict('图谱或对话已更新，请重新载入。')
            return project, state

        def connected(project, state):
            return Response({'conversation_id': connect_history(project, state, bot_id)})

        project, state = load()
        last = state['history'][-1]['turn'] if state['history'] else None
        if not last or last['block'] != block:
            if intent != 'open':
                raise LearningConflict()
        elif intent == 'open':
            if bot_id:
                with transaction.atomic():
                    return connected(*load(lock=True))
            return teaching_page(state, block)
        if intent != 'open' and state['history'][-1].get('conversation_id'):
            raise LearningConflict('请在项目对话中继续学习。')
        reservation = reserve_ai_call(request.user)
        try:
            plan = plan_teaching(project, state, data)
            with transaction.atomic():
                project, current = load(lock=True)
                event = commit_teaching(project, state, current, data, plan, reservation.request_id, submitted_at)
                response = connected(project, current) if bot_id else None
                confirmed = confirm_ai_call(reservation)
                if confirmed.status != 'succeeded' or confirmed.attempt_id != reservation.attempt_id:
                    raise LearningConflict('本轮额度预留已失效，请重新提交。')
        except Exception:
            release_ai_call(reservation)
            raise
        current['history'].append(event.content)
        current['revision'] = event.pk
        return response or teaching_page(current)

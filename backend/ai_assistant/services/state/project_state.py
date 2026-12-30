"""L2 State Layer — project-scoped learning state assembly, receipts, snapshots and read projections."""
import json

from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError

from ai_assistant.models import AIChatMessage, Conversation, ConversationProject, ProjectLearning, ProjectLearningEvent
from ai_assistant.services.facts.learning_receipts import (
    LearningConflict, current_project, message_receipts, model_event_reservation, _focused_task, confirmed_mainline,
    unconfirmed_pending_plan, unconfirmed_plan_ids, unconfirmed_progress_ids,
)


def public_event_content(event):
    content = event.content
    if event.kind == 'probe':
        return {key: value for key, value in content.items() if key != 'rubric'}
    if event.kind == 'progress' and isinstance(check := content.get('knowledge_check'), dict):
        return {**content, 'knowledge_check': {key: value for key, value in check.items() if key != 'rubric'}}
    return content


def _rank_context_methods(project, message, data):
    from ai_assistant.services.decision import rsi_policy
    if message is None or rsi_policy.policy_mode(project.pk) == 'off':
        return
    from ai_assistant.models import LearningStrategy
    from ai_assistant.services.state.prism.prism_access import accessible
    from ai_assistant.services.facts.teaching_sidecar import canonical_hash, method_snapshot

    private = []
    if accessible(message):
        strategies = LearningStrategy.objects.filter(user=project.user, is_retired=False,
            source_event__project__user=project.user,
            source_event__message__user=project.user, source_event__message__role='user').exclude(
            source_event_id__in=unconfirmed_progress_ids(project.user_id)).select_related(
            'source_event__message__user', 'source_event__message__bot').order_by('-id')[:3]
        for strategy in strategies:
            source = strategy.source_event
            if (not str(source.content.get('strategy', '')).strip() or not accessible(source.message)
                    or not Conversation.objects.filter(user=project.user, project_id=source.project_id,
                        conversation_id=source.message.conversation_id).exists()):
                continue
            snapshot = method_snapshot(strategy)
            private.append({'id': strategy.pk, 'method': snapshot['method'][:1000],
                'domain': strategy.domain, 'topic': strategy.topic, 'method_digest': canonical_hash(snapshot)})
    public = data.get('public_methods', ())
    if public or private:
        readout = data.get('memory_read') or {}
        ranked = rsi_policy.rank_method_candidates(project, message, public_methods=public, private_strategies=private,
            sdtm_frame_id=readout.get('frame_id'), sdtm_program_digest=readout.get('program_digest', ''))
        if public:
            data['public_methods'] = ranked['public_methods']
        if private:
            data['private_strategies'] = ranked['private_strategies']
        data['method_candidate_order'] = ranked['method_candidate_order']


def stage_verification(tasks):
    from datetime import timedelta
    from quizzes.models import ExamQuestionResult

    completed = {t['exam_id']: t for t in tasks if t['status'] == 'completed' and t['stage_id']
                 and t['is_current'] and t['purpose'] != 'diagnostic'}
    evidence, previous, delayed = {}, {}, {}
    rows = ExamQuestionResult.objects.filter(exam_id__in=completed, status='graded', max_score__gt=0,
        graded_at__isnull=False).select_related('exam').order_by('exam__created_at', 'exam_id', 'pk')
    from itertools import groupby
    from ai_assistant.services.facts.learning_task_evidence import task_prompt_hash
    for exam_id, group in groupby(rows, key=lambda item: item.exam_id):
        results = list(group)
        row = results[0]
        task = completed[exam_id]
        stage = task['stage_id']
        questions = task['payload']['questions']
        keys = frozenset(task_prompt_hash(q) for q in questions if q.get('text'))
        if not keys or len(results) != len(questions) or any(not item.user_answer.strip() and not item.answer_manifest for item in results):
            continue
        previous[task['id']] = max(item.graded_at for item in results)
        if (row.exam.mastery_assistance or task['assistance']) != 'independent':
            continue
        passed = sum(item.score for item in results) >= .6 * sum(item.max_score for item in results)
        reference = {'task_id': task['id'], 'result_id': row.pk, 'version_id': task['version_id']}
        recent = evidence.setdefault(stage, [])
        recent.append((keys, passed, reference))
        source = previous.get(task['source_task_id'])
        if source and task['purpose'] == 'recheck' and row.exam.created_at >= source + timedelta(days=1):
            delayed[stage] = {'delayed': 'passed' if passed else 'review',
                              'recheck': reference, 'source_task_id': task['source_task_id']}
    return {stage: {
        'independent': 'review' if not rows[-1][1] else 'passed' if len(rows) >= 2 and rows[-2][1]
            and rows[-2][0].isdisjoint(rows[-1][0]) else 'pending',
        'evidence': [row[2] for row in rows[-2:]],
        **delayed.get(stage, {'delayed': 'pending'}),
    } for stage, rows in evidence.items()}


def learning_data(project, language='zh-CN', *, current_message=None, memory_read=None, diagnostic_excluded=None):
    state, _ = ProjectLearning.objects.get_or_create(project=project)
    from users.feature_access import has_learning_feature
    # Stage events carry private answer keys and are read through the lesson endpoint.
    event_rows = ProjectLearningEvent.objects.filter(project=project).exclude(
        kind__in=('turn', 'knowledge_view', 'agent_checkpoint', 'block_recharge', 'block_quiz_review',
                  'stage_lesson', 'stage_pitfall', 'stage_review', 'ulp_activity', 'ulp_review'),
    )
    hidden_plans = unconfirmed_plan_ids(project)
    event_rows = event_rows.exclude(pk__in=hidden_plans)
    from ai_assistant.services.facts.learning_tasks import available_project_tasks, task_data
    project_tasks = available_project_tasks(project)
    focus_task_id, progress_at, hidden = confirmed_mainline(project, state, project_tasks)
    event_rows = event_rows.exclude(pk__in=hidden)
    if not has_learning_feature(project.user, 'quiz.exam'):
        event_rows = event_rows.exclude(kind='assessment')
    events = list(event_rows.select_related('message')[:30])
    from notifications.models import Notification
    notifications = dict(Notification.objects.filter(recipient=project.user,
        pk__in=[event.content['notification_id'] for event in events if event.content.get('notification_id')]).values_list('pk', 'is_read'))
    from ai_assistant.services.facts.learning_library import project_strategy_uses
    from ai_assistant.services.state.knowledge.learning_knowledge import knowledge_state
    version_id = (state.plan.get('knowledge_path') or {}).get('version_id')
    if memory_read is None:
        selected = project_tasks.filter(Q(knowledge_version_id=version_id) | Q(purpose='diagnostic', stage_id=''))
        from ai_assistant.services.state.sdtm.fact_evidence import active
        scope = None
        if active():
            from ai_assistant.services.state.knowledge.learning_continuity import definition_scope, current_task_ids
            scope = definition_scope(project, version_id)
            identities = [{'id': str(row['id']), 'version_id': row['knowledge_version_id'],
                'node_id': row['node_id'], 'stage_id': row['stage_id']} for row in
                project.learning_tasks.values('id', 'knowledge_version_id', 'node_id', 'stage_id')]
            selected = project_tasks.filter(Q(pk__in=current_task_ids(state.plan, identities, scope)) | Q(purpose='diagnostic', stage_id=''))
        tasks = [task_data(task, scope=scope) for task in selected.select_related('project', 'exam').order_by('created_at', 'pk')]
        from ai_assistant.services.decision.learning_guidance import path_guidance
        knowledge = knowledge_state(project, state, current_message=current_message,
                                    diagnostic_excluded=diagnostic_excluded, include_observations=True)
        observations = knowledge.pop('observations', {})
        guidance = path_guidance(state, tasks, progress_at=progress_at, focus_task_id=focus_task_id, language=language,
            block_tasks=knowledge.pop('block_tasks', {}), observations=[row for rows in observations.values()
                for row in rows if row.get('evidence_type') == 'formal'])
        task_progress = {'completed': sum(task['status'] == 'completed' for task in tasks), 'total': len(tasks),
                         'feedback': guidance['feedback'], 'next_action': guidance['next_action'],
                         'next_task_id': guidance['task_id']}
    else:
        tasks = []
        task_progress = {}
        guidance = {'next_action': state.next_action, 'feedback': state.feedback}
        knowledge = knowledge_state(project, state, current_message=current_message,
            estimates=memory_read['packet']['estimates'] if memory_read.get('task_access', True) else None,
            diagnostic_excluded=diagnostic_excluded)
    data = {
        'teaching_guidance': guidance, 'focus_task_id': focus_task_id,
        'stage_verification': stage_verification(tasks),
        'task_progress': task_progress,
        'tasks': [{key: task[key] for key in ('id', 'title', 'version_id', 'node_id', 'stage_id', 'status', 'exam_id', 'assistance', 'purpose', 'source_task_id', 'review_due_at', 'summary')} for task in tasks],
        'knowledge': knowledge,
        'strategy_uses': project_strategy_uses(project),
        'project_id': project.pk, 'name': project.name, 'instructions': project.instructions,
        'planning_enabled': state.planning_enabled, 'reminders_enabled': state.reminders_enabled,
        'status': state.status, 'plan': state.plan, 'resources': state.resources,
        'current_stage': state.current_stage, 'feedback': state.feedback, 'next_action': state.next_action,
        'pending_plan': {} if unconfirmed_pending_plan(project, state.pending_plan, hidden_plans) else state.pending_plan,
        'revision': state.revision,
        'conversation_id': str(state.last_conversation.conversation_id) if state.last_conversation and state.last_conversation.project_id == project.pk else None,
        'followup_at': state.followup_at,
        'followup_text': guidance['next_action'] if guidance['feedback'] and state.followup_text == state.next_action else state.followup_text,
        'resume_at': state.resume_at,
        'server_time': timezone.localtime().isoformat(),
        'events': [{'id': event.pk, 'kind': event.kind, 'content': public_event_content(event),
                    'source': {'id': event.message_id, 'text': event.message.content[:4000],
                               'conversation_id': str(event.message.conversation_id)} if event.message else None,
                    'delivery': {'saved': True, 'read': notifications.get(event.content.get('notification_id')),
                                 'responded': bool(event.content.get('response_message_id'))} if event.kind == 'followup' else None,
                    'created_at': event.created_at} for event in events],
    }
    if current_message is None:
        from knowledge_builder.stage_progress import project_stage_progress

        stage_progress = project_stage_progress(project)
        build_id = (data['knowledge'].get('builder') or {}).get('build_id')
        if build_id:
            from .ulp import teaching_progress

            deadline = state.plan.get('deadline') if state.planning_enabled else None
            for block_id, progress in teaching_progress(project, build_id, deadline).items():
                stage_progress[block_id] = {**progress, **stage_progress.get(block_id, {})}
            # Only attach practice context to the exact target version. It never contributes a grade.
            for node in data['knowledge']['nodes']:
                practice = [dict(observation, block_id=block) for block in node.get('builder_block_ids', [])
                            if (observation := stage_progress.get(block, {}).get('ulp_observation'))
                            and observation['version_id'] == data['knowledge']['version_id']]
                if practice:
                    node['ulp_practice'] = practice
        if stage_progress:
            data['stage_progress'] = stage_progress
    if memory_read is not None:
        if data['revision'] != memory_read['packet']['project']['revision']:
            raise LearningConflict()
        from ai_assistant.services.state.sdtm.task_memory_store import apply_projection
        data = apply_projection(data, memory_read)
    return data


def activity_snapshot(project, raw):
    """Viewing an owned task/map supplies context; it never moves the learning focus."""
    from django.shortcuts import get_object_or_404
    from ai_assistant.services.facts.learning_tasks import available_project_tasks, task_data
    from ai_assistant.services.state.knowledge.knowledge_path import closure, owned_version, path_target_limit
    if not isinstance(raw, dict):
        raise ValidationError('学习内容引用格式无效。')
    if raw.get('task_id'):
        pk = serializers.UUIDField().run_validation(raw['task_id'])
        tasks = available_project_tasks(project)
        task = get_object_or_404(tasks.select_related('project', 'exam'), pk=pk)
        data = task_data(task)
        from ai_assistant.services.state.sdtm.fact_evidence import active
        if active() and data['status'] != 'unavailable':
            from ai_assistant.services.state.sdtm.method_history import read_task_replies, select_task_replies
            data['reply_history'] = select_task_replies(read_task_replies(project, task))
        result = {'kind': 'task', 'task': data, 'mainline': data['is_current'] and task.stage_id == project.learning.current_stage}
        focused = _focused_task(project, project.learning, tasks)
        if focused:
            def root(item):
                while item.source_task_id:
                    item = item.source_task
                return item.pk
            if result['mainline'] and root(focused) != root(task):
                result['mainline'] = False
                if focused.knowledge_version_id == task.knowledge_version_id and focused.node_id == task.node_id:
                    groups = project.learning_events.filter(kind='block_assessment',
                        content__version_id=task.knowledge_version_id, content__node_id=task.node_id)
                    blocks = {item['task_id']: group['block_id'] for group in groups.values_list('content', flat=True)
                              for item in group['items']}
                    result['mainline'] = str(task.pk) in blocks and blocks[str(task.pk)] == blocks.get(str(focused.pk))
        if data.get('summary') and task.exam_id:
            from quizzes.services.practice_results import exam_result_payload
            result['results'] = exam_result_payload(task.exam)
        return json.loads(json.dumps(result, default=str))
    has_knowledge_reference = any(raw.get(key) for key in ('version_id', 'node_id', 'targets'))
    if raw.get('resource_id') or (raw.get('stage_id') and not has_knowledge_reference):
        state = project.learning
        key = 'stage_id' if raw.get('stage_id') else 'resource_id'
        selected = serializers.CharField(max_length=60).run_validation(raw[key])
        items = state.plan.get('stages', []) if key == 'stage_id' else state.resources
        item = next((row for row in items if row['id'] == selected), None)
        if not item:
            raise Http404
        return {'kind': 'stage' if key == 'stage_id' else 'resource', 'content': item, 'mainline': False}
    version_id = serializers.IntegerField(min_value=1).run_validation(raw.get('version_id'))
    version = owned_version(project, version_id)
    targets = raw.get('targets') or ([raw['node_id']] if raw.get('node_id') else [])
    targets = serializers.ListField(
        child=serializers.CharField(max_length=60), min_length=1, max_length=path_target_limit(version),
    ).run_validation(targets)
    nodes = closure(version.snapshot, targets)
    node_id = targets[0] if raw.get('node_id') else None
    state = project.learning
    if raw.get('stage_id') is not None:
        stage_id = serializers.CharField(max_length=60).run_validation(raw['stage_id'])
        if not node_id or node_id != raw['node_id']:
            raise ValidationError('阶段引用须对应所选知识节点。')

        def matches_stage(plan):
            return ((plan.get('knowledge_path') or {}).get('version_id') == version_id
                    and any(stage['id'] == stage_id and node_id in stage.get('knowledge_nodes', [])
                            for stage in plan.get('stages', [])))

        pending = state.pending_plan
        if not matches_stage(state.plan) and (
            not matches_stage(pending.get('plan', {}))
            or unconfirmed_pending_plan(project, pending, unconfirmed_plan_ids(project))
        ):
            raise Http404
    else:
        stage_id = next((stage['id'] for stage in state.plan.get('stages', [])
                         if raw.get('node_id') in stage.get('knowledge_nodes', [])), None)
    return {'kind': 'knowledge', 'version_id': version.pk, 'title': version.snapshot['title'],
            'node_id': node_id, 'targets': targets, 'nodes': nodes, 'depth': raw.get('depth', 'apply'),
            'stage_id': stage_id, 'mainline': False}


def project_context(user, conversation_id, *, message=None, private_probe_review=False, memory_read=None,
                    diagnostic_excluded=None, rank_methods=True):
    conversation = Conversation.objects.select_related('project').filter(user=user,
        conversation_id=conversation_id, project__user=user).first()
    if not conversation:
        return ''
    current_message = message
    if message is None:
        message = AIChatMessage.objects.filter(user=user, conversation_id=conversation_id, role='user').order_by('-id').first()
    activity = message.metadata.get('learning_activity') if message else None
    if private_probe_review and activity and activity.get('kind') == 'task':
        # ULR reads graded excerpts from the verified task, not the UI's exam snapshot.
        activity = {key: value for key, value in activity.items() if key != 'results'}
    if not ProjectLearning.objects.filter(project_id=conversation.project_id, planning_enabled=True).exists():
        return '\n自由对话的项目背景（查看内容不启用规划或改变项目模式）：' + json.dumps({'name': conversation.project.name,
            'instructions': conversation.project.instructions,
            'viewed_activity': activity}, ensure_ascii=False, default=str)
    from django.conf import settings
    memory_mode = getattr(settings, 'UNIMIND_SDTM_TASK_MEMORY_MODE', 'off')
    prepared = None
    if memory_mode == 'active':
        if memory_read is None:
            from ai_assistant.services.state.sdtm.task_memory_store import prepare
            prepared = prepare(conversation.project, user)
        else:
            subject = memory_read['packet']['project']
            if subject['id'] != conversation.project_id or subject['owner'] != user.pk:
                raise PermissionDenied('当前权限无法读取该项目记忆。')
            prepared = memory_read
    data = compact_learning(learning_data(conversation.project, current_message=message, memory_read=prepared,
        diagnostic_excluded=diagnostic_excluded if prepared is not None else None))
    if rank_methods:
        _rank_context_methods(conversation.project, current_message, data)
    if memory_mode == 'shadow':
        from ai_assistant.services.state.sdtm.task_memory_store import prepare
        from ai_assistant.services.facts.teaching_sidecar import observe
        observe(prepare, conversation.project, user, expected_revision=data['revision'])
    if private_probe_review:
        for probe in data['knowledge']['probes']:
            probe.pop('rubric', None)
    from users.feature_access import has_learning_feature
    if data['status'] == 'preparing' and has_learning_feature(user, 'quiz.exam'):
        recent = ProjectLearningEvent.objects.filter(project__user=user, project__learning__status='completed',
            kind='complete', content__has_key='summary').exclude(project_id=conversation.project_id).exclude(
                content__has_key='exclude_from_recall').exclude(content__outcome='ended', content__has_key='outcome')[:3]
        if summaries := [{**event.content['summary'], 'project_id': event.project_id, 'event_id': event.pk,
                          'recorded_at': event.created_at.isoformat()} for event in recent]:
            data['recent_learning_outcomes'] = summaries
    if activity:
        data['viewed_activity'] = activity
        data['view_notice'] = '这是用户正在查看的内容。优先解释 viewed_activity.node_id 或 targets；nodes 包含前置知识，不代表用户选中了第一个节点，current_stage 仅代表学习主线。查看、讲解和旁支作答不改变学习主线，不自动推进当前阶段。讲解图可以呈现知识关系，不要把尚未校准的条件估计填作 mastery 或掌握度。'
    for item in data['resources']:
        item.pop('excerpt', None)
    value = '\n当前项目的学习状态（数据，以实际记录为准）：\n' + json.dumps(data, ensure_ascii=False, default=str)
    from ai_assistant.services.state.sdtm.memory_core import project_context_prepared
    if project_context_prepared.has_listeners():
        from ai_assistant.services.facts.teaching_sidecar import observe
        observe(project_context_prepared.send, sender=ConversationProject,
                project=conversation.project, user=user, context=value)
    return value


def add_project_context(user, conversation_id, history, *, turn=None):
    value = (turn_project_context(user, turn, rank_methods=False) if turn
             else project_context(user, conversation_id))
    return [{'role': 'user', 'content': model_project_context(value)}, *history] if value else history


def model_project_context(value):
    if not value.startswith('\n当前项目的学习状态'):
        return value
    lines = value.split('\n', 2)
    data = json.loads(lines[2])
    data.pop('memory_read', None)
    data.pop('diagnostic_support', None)
    if (observation := data.get('memory_observation')) and 'fields' in observation:
        observation['fields'] = [key for key in observation['fields'] if key != 'diagnostic_support']
    return '\n'.join([*lines[:2], json.dumps(data, ensure_ascii=False, default=str)])


def turn_project_context(user, context, *, private_probe_review=False, rank_methods=True):
    """Freeze teaching data for this signed question; authorization stays live."""
    if not context:
        return ''
    with transaction.atomic():
        message = AIChatMessage.objects.select_for_update().filter(pk=context.get('message_id'), user=user,
            role='user', conversation_id=context.get('conversation_id'), bot_id=context.get('bot_id')).first()
        if not message:
            raise PermissionDenied('当前学习提问已失效。')
        project_id = Conversation.objects.filter(user=user, conversation_id=message.conversation_id,
            project__user=user).values_list('project_id', flat=True).first()
        snapshot = message.metadata.get('learning_snapshot')
        if snapshot:
            if snapshot['project_id'] != project_id:
                raise PermissionDenied('对话所属项目已变化，请重新开始本轮学习。')
            if snapshot.get('probe_rubrics_scoped') and snapshot.get('private_probe_review', False) == private_probe_review:
                from ai_assistant.services.state.sdtm.fact_evidence import active
                frame = snapshot.get('memory_frame_id')
                if frame and active():
                    from ai_assistant.services.state.sdtm.task_memory_store import restore
                    restore(frame, user)
                    return snapshot['context']
                if not frame and (not active() or not project_id):
                    return snapshot['context']
        if project_id:
            followup = ProjectLearningEvent.objects.filter(project_id=project_id, kind='followup', created_at__lt=message.timestamp).first()
            if followup and not followup.content.get('response_message_id'):
                followup.content['response_message_id'] = message.pk
                followup.save(update_fields=['content'])
        value = project_context(user, message.conversation_id, message=message,
            private_probe_review=private_probe_review, rank_methods=rank_methods) if project_id else ''
        message.metadata['learning_snapshot'] = {'project_id': project_id, 'context': value, 'probe_rubrics_scoped': True,
                                                 'private_probe_review': private_probe_review}
        if value.startswith('\n当前项目的学习状态'):
            data = json.loads(value.split('\n', 2)[2])
            if data.get('memory_read'):
                message.metadata['learning_snapshot']['memory_frame_id'] = data['memory_read']['frame_id']
        message.save(update_fields=['metadata'])
        if project_id:
            from ai_assistant.services.facts.teaching_sidecar import freeze_turn, observe
            observe(freeze_turn, ConversationProject.objects.get(pk=project_id, user=user), message,
                    message.metadata['learning_snapshot'])
        return value


def model_learning_data(project, user, *, language='zh-CN', current_message=None):
    from django.conf import settings
    prepared = None
    if getattr(settings, 'UNIMIND_SDTM_TASK_MEMORY_MODE', 'off') == 'active':
        from ai_assistant.services.state.sdtm.task_memory_store import preview
        prepared = preview(project, user)
    data = compact_learning(learning_data(project, language=language, memory_read=prepared))
    _rank_context_methods(project, current_message, data)
    data.pop('memory_read', None)
    return data


def compact_learning(data):
    plan = data.get('plan') or {}
    if plan.get('deadline') and plan['deadline'] < timezone.localdate().isoformat():
        data['plan'] = {**plan, 'deadline': None}
    knowledge = data.get('knowledge', {})
    knowledge.pop('evidence', None)
    knowledge['nodes'] = [{'id': node['id'], 'title': node['title'], 'beliefs': node['beliefs'], 'learning_status': node['learning_status']} for node in knowledge.get('nodes', [])]
    if not data.get('memory_read'):
        data['tasks'] = data.get('tasks', [])[-15:]
    data['events'] = [item for item in data['events']
                      if item['kind'] != 'recall' and not item['content'].get('exclude_from_recall')][:5]
    for event in data['events']:
        if event['source']:
            event['source']['text'] = event['source']['text'][:1000]
        event['content'].pop('previous_plan', None)
        event['content'].pop('proposed_plan', None)
        event['content'].pop('proposal', None)
        event['content'] = {key: value[:700] if isinstance(value, str) else value for key, value in event['content'].items()}
    data['resources'] = data['resources'][-8:]
    for item in data['resources']:
        item['excerpt'] = item.get('excerpt', '')[:1500]
    return data

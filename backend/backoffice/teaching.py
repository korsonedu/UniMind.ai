"""Directus teaching operations; all content uses the configured Korson scope."""
import logging
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers

from ai_assistant.models import AIChatMessage, Bot, Conversation
from ai_assistant.services.teaching_sidecar import canonical_hash
from ai_assistant.services.ulr_config import ulr_enabled
from quizzes.models import ContentPipelineTask, KnowledgePoint, Question
from quizzes.serializers import ContentPipelineTaskSerializer
from quizzes.tasks import (question_pipeline_delivery, question_pipeline_may_have_partial_result,
                           question_pipeline_recovery_due, resume_question_pipeline)
from .common import content_institution, identity, paginate
from .tasks import TEACHING_JOB_KINDS

DIFFICULTIES = ['entry', 'easy', 'normal', 'hard', 'extreme']
TEACHING_QUEUE_RECOVERY_DELAY = timedelta(minutes=5)


def scoped(model):
    return model.objects.filter(institution=content_institution(required=True))


def students():
    scope = content_institution(required=True)
    now = timezone.now()
    explicit = Q(course_student_status__is_course_student=True)
    legacy = Q(course_student_status__isnull=True, institution=scope) & (
        Q(is_member=True) & (Q(membership_expires_at__isnull=True) | Q(membership_expires_at__gt=now)) |
        Q(learning_grants__revoked=False, learning_grants__starts_at__lte=now, learning_grants__expires_at__gt=now))
    return get_user_model().objects.filter(explicit | legacy, is_active=True,
        is_superuser=False, is_staff=False).distinct()


def list_students(request, data):
    qs = students().order_by('nickname', 'id')
    if data.get('search'):
        query = str(data['search'])[:200]
        qs = qs.filter(Q(nickname__icontains=query) | Q(username__icontains=query) | Q(email__icontains=query))
    return paginate(qs, data, lambda row: {'id': row.pk, 'name': row.nickname or row.username, 'email': row.email})


def student(data):
    qs = students()
    if data.get('student_id'):
        return get_object_or_404(qs, pk=identity(data, 'student_id'))
    name = str(data.get('student_name') or data.get('name') or '').strip()
    if not name:
        raise serializers.ValidationError('请选择学员。')
    matches = list(qs.filter(Q(nickname__icontains=name) | Q(username__icontains=name))[:2])
    if len(matches) != 1:
        raise serializers.ValidationError('学员未找到或姓名不唯一，请指定学员 ID。')
    return matches[0]


def bot():
    scope = content_institution(required=True)
    item = Bot.objects.filter(bot_type='exam_generator', is_active=True, institution=scope).first()
    if not item:
        item = Bot.objects.filter(bot_type='exam_generator', is_active=True, institution__isnull=True).first()
    if not item:
        raise serializers.ValidationError('请先配置工作台 Bot。')
    return item


def owned_tasks(request):
    qs = scoped(ContentPipelineTask).filter(
        Q(payload__kind__isnull=True) | ~Q(payload__kind__in=['chat', 'restored', 'notification']) |
        Q(created_by=request.user)).filter(Q(payload__notification_receipt_hidden__isnull=True) |
                                          Q(payload__notification_receipt_hidden=False))
    qs = qs.filter(Q(payload__arc_confirmation__isnull=True) | Q(created_by=request.user),
        Q(payload__arc_receipt_hidden__isnull=True) | Q(payload__arc_receipt_hidden=False))
    from .tasks import expire_stale_teaching_tasks
    expire_stale_teaching_tasks(qs)
    return qs


def task_object(request, data, lock=False):
    qs = owned_tasks(request)
    if lock:
        qs = qs.select_for_update()
    return get_object_or_404(qs, pk=identity(data))


def task_item(task, detail=False):
    result = dict(ContentPipelineTaskSerializer(task).data)
    if not detail:
        result.pop('result', None)
        result['payload'] = {key: (task.payload or {}).get(key) for key in
            ('kind', 'current_stage', 'status_text', 'conversation_id', 'stages')}
    return result


def list_tasks(request, data):
    qs = owned_tasks(request).order_by('-created_at', '-id')
    if data.get('status'):
        qs = qs.filter(status=serializers.ChoiceField(choices=ContentPipelineTask.STATUS_CHOICES).run_validation(data['status']))
    if data.get('search'):
        qs = qs.filter(title__icontains=str(data['search'])[:200])
    if data.get('task_type'):
        qs = qs.filter(task_type=str(data['task_type']))
    return paginate(qs, data, task_item)


def task_detail(request, data):
    task = task_object(request, data)
    direct_resume = (task.status in ('pending', 'running') and owned_question_pipeline(task, request.user.pk)
                     and question_pipeline_recovery_due(task) and not question_pipeline_may_have_partial_result(task))
    return {**task_item(task, True), 'can_resume': bool(direct_resume) or (
        can_requeue(task, request.user.pk) and queue_recovery_due(task))}


def owned_question_pipeline(task, operator_id):
    delivery = question_pipeline_delivery(task)
    if delivery and task.created_by_id == operator_id and (ulr_enabled() or task.payload.get('requires_ulr') is True):
        return delivery


def can_requeue(task, operator_id):
    return (ulr_enabled() and task.created_by_id == operator_id and task.status == 'pending'
            and task.started_at is None and task.payload.get('kind') in TEACHING_JOB_KINDS)


def queue_recovery_due(task):
    return task.updated_at <= timezone.now() - TEACHING_QUEUE_RECOVERY_DELAY


def metrics(request, data):
    days = serializers.IntegerField(min_value=1, max_value=90).run_validation(data.get('days', 14))
    qs = owned_tasks(request).filter(task_type='ai_generate', created_at__gte=timezone.now()-timedelta(days=days))
    total = qs.count()
    by_status = {row['status']: row['count'] for row in qs.values('status').annotate(count=Count('id'))}
    pipeline_rows = [row.result.get('pipeline', {}) for row in qs if isinstance(row.result, dict) and row.result.get('pipeline')]
    passed = sum(int(row.get('review_passed') or 0) for row in pipeline_rows)
    rejected = sum(int(row.get('review_rejected') or 0) for row in pipeline_rows)
    return {'window_days': days, 'total': total, 'by_status': by_status,
        'completion_rate': round(by_status.get('completed', 0)*100/max(total, 1), 2),
        'pipeline_quality': {'review_passed': passed, 'review_rejected': rejected,
            'schema_ok': sum(row.get('schema_ok') is True for row in pipeline_rows)},
        'top_errors': list(qs.filter(status='failed').values('error_message').annotate(count=Count('id')).order_by('-count')[:5]),
        'daily': list(qs.extra(select={'day': 'date(created_at)'}).values('day').annotate(count=Count('id')).order_by('day'))}


def stats(request, data):
    qs = scoped(Question)
    return {'questions': qs.count(), 'knowledge_points': scoped(KnowledgePoint).filter(level='kp').count(),
        'students': students().count(), 'review_tasks': owned_tasks(request).filter(status='review').count(),
        'by_subject': list(qs.values('knowledge_point__subject').annotate(count=Count('id')).order_by('-count')),
        'by_difficulty': list(qs.values('difficulty_level').annotate(count=Count('id'))),
        'by_type': list(qs.values('q_type').annotate(count=Count('id')))}


def search_knowledge(request, data):
    qs = scoped(KnowledgePoint).filter(name__icontains=str(data.get('query', ''))[:200])
    if data.get('subject'):
        qs = qs.filter(subject=str(data['subject']))
    return paginate(qs.order_by('order', 'id'), data, lambda row: {
        'id': row.pk, 'name': row.name, 'code': row.code, 'level': row.level,
        'subject': row.subject, 'description': row.description})


def browse(request, data):
    from articles.models import Article
    from courses.models import Course
    kind = serializers.ChoiceField(choices=['courses', 'questions', 'articles']).run_validation(data.get('kind'))
    model = {'courses': Course, 'questions': Question, 'articles': Article}[kind]
    qs = scoped(model)
    field = 'text' if kind == 'questions' else 'title'
    if data.get('query'):
        qs = qs.filter(**{field+'__icontains': str(data['query'])[:200]})
    return paginate(qs.order_by('-created_at'), data, lambda row: {'id': row.pk,
        'title': getattr(row, field), 'description': getattr(row, 'description', ''),
        'content': getattr(row, 'content', ''), 'q_type': getattr(row, 'q_type', ''),
        'answer': getattr(row, 'correct_answer', '')})


def student_detail(request, data):
    from users.views import _build_report_data
    item = student(data)
    start = serializers.DateTimeField().run_validation(data['date_from']) if data.get('date_from') else timezone.now()-timedelta(days=30)
    end = serializers.DateTimeField().run_validation(data['date_to']) if data.get('date_to') else timezone.now()
    if start > end:
        raise serializers.ValidationError('开始时间应早于结束时间。')
    return {'student_id': item.pk, 'student_name': item.nickname or item.username,
        'date_from': start.isoformat(), 'date_to': end.isoformat(), 'report': _build_report_data(item, start, end)}


def conversations(request, data):
    qs = Conversation.objects.filter(user=request.user, bot__bot_type='exam_generator')
    return paginate(qs.order_by('-updated_at'), data, lambda row: {
        'id': str(row.conversation_id), 'title': row.title, 'updated_at': row.updated_at})


def history(request, data):
    cid = serializers.UUIDField().run_validation(data.get('conversation_id'))
    get_object_or_404(Conversation, conversation_id=cid, user=request.user, bot__bot_type='exam_generator')
    messages = AIChatMessage.objects.filter(user=request.user, conversation_id=cid, bot__bot_type='exam_generator').order_by('-timestamp', '-id')
    result = paginate(messages, data, lambda row: {'id': row.pk, 'role': row.role, 'content': row.content,
        'metadata': row.metadata, 'timestamp': row.timestamp})
    result['items'].reverse()
    result['tasks'] = [task_item(row, True) for row in scoped(ContentPipelineTask).filter(
        created_by=request.user, payload__conversation_id=str(cid)).order_by('-id')[:20]]
    return result


def locked_actor(request):
    # Serialize retries for one administrator without a new idempotency table.
    return get_user_model().objects.select_for_update().get(pk=request.user.pk)


def request_key(data):
    return str(serializers.UUIDField().run_validation(data.get('request_id')))


def create_task(request, data, kind, payload, title):
    actor = locked_actor(request)
    key = request_key(data)
    existing = scoped(ContentPipelineTask).filter(created_by=request.user, request_id=key).first()
    if existing and existing.payload.get('arc_confirmation'):
        _confirm_arc_authority(actor, data)
        if (kind != 'arc' or (data.get('source_task_id') and
                identity(data, 'source_task_id') != existing.payload['arc_confirmation'])
                or any(existing.payload.get(field) != value for field, value in arc_parameters(data).items())):
            raise serializers.ValidationError('精修参数已改变，请按原草稿确认。')
        if existing.status == 'cancelled':
            raise serializers.ValidationError('原精修草稿已取消，请重新准备。')
        if existing.status != 'draft':
            request.backoffice_no_change = True
            return task_item(existing, True)
        if existing.payload.get('requires_ulr') and not ulr_enabled():
            raise serializers.ValidationError('这份精修草稿需要 ULR，请在该运行配置恢复后确认。')
        task = existing
        if ulr_enabled():
            task.payload['requires_ulr'] = True
        task.status = 'pending'
        task.save(update_fields=['payload', 'status', 'updated_at'])
    elif existing:
        request.backoffice_no_change = True
        return task_item(existing, True)
    else:
        if kind == 'arc' and payload.get('arc_confirmation'):
            _confirm_arc_authority(actor, data)
        elif kind == 'arc' and ulr_enabled() and (
                'source_task_id' in data or data.get('confirmed') is True):
            _confirm_arc_authority(actor, data)
            source_id = identity(data, 'source_task_id')
            parameters = arc_parameters(data)
            confirmations = _saved_chat_confirmations(actor, source_id, content_institution(required=True))
            if not any(item['type'] == 'arc' and item['payload']['request_id'] == key
                       and arc_parameters(item['payload']) == parameters for item in confirmations):
                raise serializers.ValidationError('精修参数已改变，请按原草稿确认。')
            payload = {**parameters, 'arc_confirmation': source_id}
        if ulr_enabled():
            payload = {**payload, 'requires_ulr': True}
        task = ContentPipelineTask.objects.create(created_by=request.user, institution=content_institution(required=True),
            task_type='ai_generate' if kind in ['quick', 'arc', 'bulk', 'parse'] else 'other',
            title=title[:200], status='pending', payload={'kind': kind, **payload}, request_id=key)
    enqueue_teaching_task(task)
    return task_item(task, True)


def enqueue_teaching_task(task, *, previous_queue_time=None):
    from .tasks import run_teaching_task

    def enqueue():
        try:
            run_teaching_task.delay(task.pk)
        except Exception:
            logging.getLogger(__name__).exception('Teaching task enqueue failed: %s', task.pk)
            pending = ContentPipelineTask.objects.filter(pk=task.pk, status='pending', updated_at=task.updated_at)
            message = '任务队列暂不可用，请稍后重试。'
            if previous_queue_time is not None:
                pending.update(updated_at=previous_queue_time, error_message=message)
            else:
                pending.update(status='failed', error_message=message, finished_at=timezone.now())
    transaction.on_commit(enqueue)


def parse_enabled():
    return ulr_enabled() or settings.UNIMIND_DSH_TEACHING_ENABLED


def generation_parameters(data, kind):
    return {'difficulty': serializers.ChoiceField(choices=DIFFICULTIES).run_validation(data.get('difficulty', 'normal')),
        'count': serializers.IntegerField(min_value=1, max_value=1000 if kind == 'bulk' else 100).run_validation(data.get('count', 5)),
        'types': serializers.ListField(child=serializers.ChoiceField(choices=['objective', 'subjective:noun', 'subjective:short', 'subjective:essay', 'subjective:calculate']), required=False).run_validation(data.get('types', []))}


def launch(request, data):
    kind = serializers.ChoiceField(choices=['quick', 'arc', 'bulk', 'parse']).run_validation(data.get('kind', 'quick'))
    if kind == 'parse':
        if not parse_enabled():
            raise serializers.ValidationError('教研解析尚未开通，可继续人工录入题目。')
        ids = validate_kps(data.get('kp_ids'))
        if len(ids) != 1:
            raise serializers.ValidationError('文本解析须选定一个考点，其他考点请分批录入。')
        text = serializers.CharField(max_length=10000).run_validation(data.get('raw_text'))
        try:
            size = len(text.encode())
        except UnicodeEncodeError:
            raise serializers.ValidationError('资料包含无法编码的字符，请检查后重试。') from None
        if size > 40000:
            raise serializers.ValidationError('资料超过本次解析范围，请分批录入。')
        return create_task(request, data, kind, {'kp_ids': ids, 'raw_text': text}, '文本解析，人工审核')
    payload = generation_parameters(data, kind)
    if kind == 'bulk':
        payload['subject'] = serializers.CharField(max_length=120).run_validation(data.get('subject'))
        payload['kp_code'] = str(data.get('kp_code') or '')
        payload['difficulty_dist'] = distribution(data.get('difficulty_dist'), DIFFICULTIES)
        payload['type_dist'] = distribution(data.get('type_dist'), ['objective', 'subjective'])
        if not scoped(KnowledgePoint).filter(level='kp', subject=payload['subject']).exists():
            raise serializers.ValidationError('该学科在科晟内容范围内没有考点。')
    else:
        payload['kp_ids'] = validate_kps(data.get('kp_ids'))
    return create_task(request, data, kind, payload, str(data.get('title') or {'quick': '快速出题', 'arc': 'ARC 精修', 'bulk': '批量初始化'}[kind]))


def distribution(value, choices):
    if value is None:
        return {}
    result = serializers.DictField(child=serializers.FloatField(min_value=0)).run_validation(value)
    if not result or set(result)-set(choices) or sum(result.values()) <= 0:
        raise serializers.ValidationError('比例须包含有效分类及正数权重。')
    total = sum(result.values())
    return {key: weight/total for key, weight in result.items()}


def validate_kps(value):
    ids = serializers.ListField(child=serializers.IntegerField(min_value=1), min_length=1, max_length=100).run_validation(value)
    if scoped(KnowledgePoint).filter(pk__in=set(ids), level='kp').count() != len(set(ids)):
        raise serializers.ValidationError('考点不在科晟内容范围内。')
    return list(dict.fromkeys(ids))


def arc_parameters(data):
    parameters = generation_parameters(data, 'arc')
    ids = validate_kps(data.get('kp_ids'))
    per_point, remainder = divmod(parameters['count'], len(ids))
    declared = serializers.IntegerField(min_value=1, max_value=10).run_validation(data.get('questions_per_kp', per_point))
    if remainder or not 1 <= per_point <= 10 or declared != per_point:
        raise serializers.ValidationError('精修草稿须为每个考点指定相同题量，每个考点 1 至 10 题。')
    return {**parameters, 'kp_ids': ids, 'questions_per_kp': per_point}


def save_arc_draft(source, preview):
    ContentPipelineTask.objects.create(created_by_id=source.created_by_id, institution_id=source.institution_id,
        task_type='ai_generate', title='ARC 精修', status='draft', request_id=preview['request_id'],
        payload={'kind': 'arc', 'arc_confirmation': source.pk, 'requires_ulr': True, **arc_parameters(preview)})


def _confirm_arc_authority(actor, data):
    from users.permissions import is_platform_admin
    require_confirmation(data)
    if not is_platform_admin(actor):
        raise serializers.ValidationError('管理员权限已变化，请重新登录。')


def _saved_chat_confirmations(user, source_id, scope):
    task = ContentPipelineTask.objects.filter(pk=source_id, created_by=user, institution=scope,
        payload__kind='chat', status__in=('completed', 'review')).first()
    return (task.result or {}).get('confirmations', []) if task else []


def chat(request, data):
    message = serializers.CharField(max_length=16000).run_validation(data.get('message'))
    cid = serializers.UUIDField().run_validation(data.get('conversation_id'))
    selected_bot = bot()
    locked_actor(request)
    existing = Conversation.objects.filter(conversation_id=cid).first()
    if existing and (existing.user_id != request.user.pk or existing.bot.bot_type != 'exam_generator'):
        raise serializers.ValidationError('会话不存在。')
    if not existing:
        Conversation.objects.create(user=request.user, bot=selected_bot, conversation_id=cid, title=message[:120])
    from .tasks import expire_stale_teaching_tasks
    expire_stale_teaching_tasks(scoped(ContentPipelineTask).filter(created_by=request.user, payload__conversation_id=str(cid)))
    active = scoped(ContentPipelineTask).filter(created_by=request.user, payload__conversation_id=str(cid), status__in=['pending', 'running']).exclude(request_id=request_key(data)).exists()
    if active:
        raise serializers.ValidationError('此会话仍有任务正在处理，请稍候。')
    return create_task(request, data, 'chat', {'message': message, 'bot_id': existing.bot_id if existing else selected_bot.pk,
        'conversation_id': str(cid)}, message[:60])


def require_confirmation(data):
    if data.get('confirmed') is not True:
        raise serializers.ValidationError('请先预览并明确确认操作。')


def review(request, data):
    require_confirmation(data)
    task = task_object(request, data, True)
    if task.status in ['completed', 'cancelled']:
        request.backoffice_no_change = True
        return {'id': task.pk, 'status': task.status, 'saved': (task.result or {}).get('saved', 0)}
    if task.status != 'review':
        raise serializers.ValidationError('该任务尚未进入人工审核。')
    action = serializers.ChoiceField(choices=['approve', 'reject']).run_validation(data.get('action'))
    if action == 'approve':
        source = (task.result or {}).get('questions') or []
        indices = serializers.ListField(child=serializers.IntegerField(min_value=0), min_length=1).run_validation(data.get('question_indices'))
        edited = serializers.DictField(child=serializers.DictField()).run_validation(data.get('edited_questions', {}))
        selected = []
        for index in dict.fromkeys(indices):
            if index >= len(source):
                raise serializers.ValidationError('题目序号已失效，请刷新。')
            question = dict(edited.get(str(index), source[index]))
            validate_kps([question.get('kp_id') or question.get('knowledge_point_id')])
            selected.append(question)
        from .quizzes import save_question
        for question in selected:
            points = question.get('grading_points')
            if isinstance(points, list):
                points = '\n'.join(str(point) for point in points)
            save_question(request, {'knowledge_point': question.get('kp_id') or question.get('knowledge_point_id'),
                'text': question.get('question') or question.get('text'),
                'q_type': question.get('q_type', 'objective'),
                'subjective_type': question.get('subjective_type') or None,
                'difficulty_level': question.get('difficulty_level', 'normal'),
                'options': question.get('options'), 'correct_answer': question.get('answer') or question.get('correct_answer'),
                'grading_points': points or '', 'rubric': question.get('rubric'),
                'ai_answer': question.get('explanation') or ''})
        saved = len(selected)
        task.result = {**(task.result or {}), 'saved': saved, 'saved_indices': indices}
    task.status = 'completed' if action == 'approve' else 'cancelled'
    task.finished_at = timezone.now()
    task.save(update_fields=['result', 'status', 'finished_at', 'updated_at'])
    return {'id': task.pk, 'status': task.status, 'saved': (task.result or {}).get('saved', 0)}


def retry(request, data):
    source = task_object(request, data, lock=True)
    if source.payload.get('legacy_review_reference'):
        raise serializers.ValidationError('该旧批量出题已经结案。')
    failed_bulk = source.status == 'failed' and source.payload.get('bulk_mode') is True
    if failed_bulk and question_pipeline_may_have_partial_result(source):
        raise serializers.ValidationError('旧批量出题可能已经入库，请先核对原任务结果。')
    if ((failed_bulk or source.status in ('pending', 'running', 'completed', 'review'))
            and (delivery := owned_question_pipeline(source, request.user.pk))):
        try:
            queued = resume_question_pipeline(source, delivery)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from None
        if not queued:
            request.backoffice_no_change = True
        return task_item(source, True)
    if can_requeue(source, request.user.pk):
        previous_queue_time = source.updated_at
        if queue_recovery_due(source) and ContentPipelineTask.objects.filter(
                pk=source.pk, status='pending', updated_at=previous_queue_time).update(
                payload={**source.payload, 'requires_ulr': True}, updated_at=timezone.now(), error_message=''):
            source.refresh_from_db()
            enqueue_teaching_task(source, previous_queue_time=previous_queue_time)
        else:
            request.backoffice_no_change = True
            source.refresh_from_db()
        return task_item(source, True)
    if source.status not in ['failed', 'cancelled']:
        raise serializers.ValidationError('只能重试失败或已取消的任务。')
    payload = source.payload or {}
    if payload.get('requires_ulr') and not ulr_enabled():
        raise serializers.ValidationError('这条任务需要 ULR，请在该运行配置恢复后重试。')
    kind = payload.get('kind')
    if kind not in ['quick', 'arc', 'bulk', 'parse', 'chat', 'report']:
        # Legacy ARC/bulk tasks contain enough parameters to rerun the original service.
        kind = 'bulk' if payload.get('subject') and payload.get('total_target') else 'arc' if payload.get('kp_ids') else None
    if not kind:
        raise serializers.ValidationError('该历史任务缺少可执行参数，不能自动重试。')
    clean = {key: value for key, value in payload.items()
             if key not in ['kind', 'stages', 'current_stage', 'status_text', 'requires_ulr']}
    if kind == 'parse':
        return launch(request, {**clean, 'kind': 'parse', 'request_id': data.get('request_id')})
    if kind == 'bulk':
        clean.setdefault('count', clean.get('total_target', 500))
    elif kind in ['quick', 'arc']:
        validate_kps(clean.get('kp_ids'))
        clean.setdefault('count', clean.get('questions_per_kp', 3)*len(clean['kp_ids']))
        if kind == 'arc' and clean.get('arc_confirmation'):
            data = {**data, **clean, 'confirmed': True, 'source_task_id': clean['arc_confirmation']}
    return create_task(request, data, kind, clean, '[重试] '+source.title)


def delete_task(request, data):
    require_confirmation(data)
    locked_actor(request)
    qs = owned_tasks(request).select_for_update().filter(pk=identity(data))
    task = qs.first()
    if task and task.status in ['pending', 'running']:
        raise serializers.ValidationError('任务执行中，暂不能删除。')
    if task:
        if task.payload.get('kind') == 'notification' and task.payload.get('preview_digest'):
            # Remove it from the task list while keeping the confirmed send idempotent.
            task.payload['notification_receipt_hidden'] = True
            task.save(update_fields=['payload', 'updated_at'])
        elif task.payload.get('arc_confirmation'):
            task.payload['arc_receipt_hidden'] = True
            if task.status == 'draft':
                task.status = 'cancelled'
                task.finished_at = timezone.now()
            task.save(update_fields=['payload', 'status', 'finished_at', 'updated_at'])
        else:
            task.delete()
    else:
        request.backoffice_no_change = True
    return {'id': identity(data), 'deleted': True}


NOTIFICATION_PREVIEW_SALT = 'unimind.teaching.notification-preview.v1'


def _notification_text(data):
    return {'title': serializers.CharField(max_length=200).run_validation(data.get('title', '学习提醒')),
            'content': serializers.CharField(max_length=10000).run_validation(data.get('content'))}


def _notification_digest(data):
    return canonical_hash({'student_id': identity(data, 'student_id'), 'recipient': data.get('recipient'),
                           **_notification_text(data)})


def notification_draft(data):
    item = student(data)
    return {'student_id': item.pk, 'recipient': item.nickname or item.username, 'request_id': str(uuid4()),
            **_notification_text(data)}


def seal_notification_preview(user, preview):
    scope = content_institution(required=True)
    claims = [user.pk, scope.pk if scope else None, preview['request_id'], _notification_digest(preview)]
    return {**preview, 'preview_token': signing.dumps(claims, salt=NOTIFICATION_PREVIEW_SALT)}


def notification_preview(request, data):
    preview = notification_draft(data)
    return seal_notification_preview(request.user, preview) if ulr_enabled() else preview


def _require_notification_preview(user, scope, key, digest, data):
    if 'preview_token' in data:
        token = data['preview_token']
        try:
            if isinstance(token, str) and signing.loads(token, salt=NOTIFICATION_PREVIEW_SALT) == [
                user.pk, scope.pk if scope else None, key, digest,
            ]:
                return
        except signing.BadSignature:
            pass
    elif data.get('source_task_id'):
        confirmations = _saved_chat_confirmations(user, identity(data, 'source_task_id'), scope)
        for confirmation in confirmations:
            preview = confirmation['payload']
            if (confirmation['type'] == 'notification' and 'preview_token' not in preview
                    and preview['request_id'] == key and _notification_digest(preview) == digest):
                return
    raise serializers.ValidationError('通知内容与已确认的预览不一致，请重新预览。')


def send_notification(request, data):
    require_confirmation(data)
    actor = locked_actor(request)
    key = request_key(data)
    scope = content_institution(required=True)
    existing = ContentPipelineTask.objects.filter(created_by=actor, institution=scope, request_id=key,
                                                   payload__kind='notification').first()
    if ulr_enabled() or 'preview_token' in data or (existing and existing.payload.get('preview_digest')):
        from users.permissions import is_platform_admin
        if not is_platform_admin(actor):
            raise serializers.ValidationError('管理员权限已变化，请重新登录。')
    if existing:
        if (digest := existing.payload.get('preview_digest')) and digest != _notification_digest(data):
            raise serializers.ValidationError('该请求已用于另一份通知，请重新预览。')
        request.backoffice_no_change = True
        return existing.result
    preview = notification_draft(data)
    payload = {'kind': 'notification'}
    if ulr_enabled() or 'preview_token' in data:
        digest = _notification_digest(preview)
        if digest != _notification_digest(data):
            raise serializers.ValidationError('通知接收人已变化，请重新预览。')
        _require_notification_preview(actor, scope, key, digest, data)
        payload['preview_digest'] = digest
    from notifications.models import Notification
    notification = Notification.objects.create(recipient_id=preview['student_id'], title=preview['title'], content=preview['content'], ntype='system', link='/xiaoyu')
    result = {'id': notification.pk, 'recipient': preview['recipient'], 'sent': True}
    ContentPipelineTask.objects.create(created_by=actor, institution=scope, task_type='other',
        status='completed', title=preview['title'], payload=payload, result=result, request_id=key, finished_at=timezone.now())
    return result


def restore_draft(request, data):
    locked_actor(request)
    message = get_object_or_404(AIChatMessage, pk=identity(data, 'message_id'), user=request.user,
        bot__bot_type='exam_generator', role='assistant')
    existing = scoped(ContentPipelineTask).filter(created_by=request.user, payload__source_message_id=message.pk).first()
    if existing:
        request.backoffice_no_change = True
        return task_item(existing, True)
    metadata = message.metadata or {}
    if metadata.get('task_id'):
        original = get_object_or_404(scoped(ContentPipelineTask), pk=metadata['task_id'], created_by=request.user)
        request.backoffice_no_change = True
        return task_item(original, True)
    questions = metadata.get('generated_questions') or metadata.get('questions') or []
    if not isinstance(questions, list) or not questions:
        raise serializers.ValidationError('这条消息没有可恢复的生成题目。')
    for question in questions:
        if not isinstance(question, dict):
            raise serializers.ValidationError('历史题目格式无效。')
        validate_kps([question.get('kp_id') or question.get('knowledge_point_id')])
    item = ContentPipelineTask.objects.create(created_by=request.user, institution=content_institution(required=True),
        task_type='ai_generate', status='review', title='恢复历史生成题目', progress=100,
        payload={'kind': 'restored', 'source_message_id': message.pk, 'conversation_id': str(message.conversation_id)},
        result={'questions': questions}, request_id=request_key(data), finished_at=timezone.now())
    return task_item(item, True)


def notification_config(request, data):
    from users.models_commercial import InstitutionNotificationConfig
    scope = content_institution(required=True)
    if scope is None:
        return {'supported': False, 'configured': False,
            'message': '当前使用全局内容范围；旧通知配置只支持机构归属，尚无对应全局配置。'}
    config = InstitutionNotificationConfig.objects.filter(institution=scope).first()
    return {'supported': True, 'configured': config is not None,
        'enabled': config.enabled if config else False,
        'channel': config.channel if config else InstitutionNotificationConfig.Channel.EMAIL,
        'due_threshold': config.due_threshold if config else 5}


def save_notification_config(request, data):
    from users.models_commercial import InstitutionNotificationConfig
    scope = content_institution(required=True)
    if scope is None:
        raise serializers.ValidationError('全局内容范围尚无对应的到期提醒配置。')
    locked_actor(request)
    values = {'enabled': serializers.BooleanField().run_validation(data.get('enabled')),
        'channel': serializers.ChoiceField(choices=InstitutionNotificationConfig.Channel.choices).run_validation(data.get('channel')),
        'due_threshold': serializers.IntegerField(min_value=1, max_value=100).run_validation(data.get('due_threshold'))}
    config, created = InstitutionNotificationConfig.objects.get_or_create(institution=scope, defaults=values)
    if not created:
        if all(getattr(config, key) == value for key, value in values.items()):
            request.backoffice_no_change = True
        else:
            for key, value in values.items():
                setattr(config, key, value)
            config.save(update_fields=[*values, 'updated_at'])
    return {'id': config.pk, 'supported': True, 'configured': True, **values}


def report(request, data):
    item = student(data)
    return create_task(request, data, 'report', {'student_id': item.pk, 'date_from': data.get('date_from'), 'date_to': data.get('date_to')}, '学情报告：'+(item.nickname or item.username))


READS = {'teaching.stats': stats, 'teaching.knowledge': search_knowledge,
    'teaching.browse': browse, 'teaching.student': student_detail, 'teaching.students': list_students,
    'teaching.conversations': conversations, 'teaching.history': history,
    'teaching.notification.preview': notification_preview, 'teaching.notification.config': notification_config,
    'pipeline.list': list_tasks, 'pipeline.detail': task_detail, 'pipeline.metrics': metrics}
WRITES = {'teaching.chat': chat, 'teaching.generate': launch, 'teaching.report': report,
    'teaching.notification.send': send_notification, 'teaching.notification.config.save': save_notification_config,
    'teaching.restore': restore_draft, 'pipeline.review': review,
    'pipeline.retry': retry, 'pipeline.delete': delete_task}

"""Prepare and grade student-confirmed diagnostics."""
import hashlib
import json
import time
from uuid import NAMESPACE_URL, uuid4, uuid5

from django.contrib.auth import get_user_model
from django.core import signing
from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from ai_assistant.models import DshSubmission
from core.utils import get_content_institution_id
from quizzes.services.diagnostic_service import (
    DiagnosticAnswerInput, DIAGNOSTIC_TIME_LIMIT_SECONDS, generate_diagnostic_questions,
    grade_diagnostic_answers, initialize_memorix_from_diagnostic,
)
from users.feature_access import has_learning_feature
from users.models import AIUsageReservation
from ai_assistant.services.dsh_runtime import site_request_lock, quota_write_lock


SALT = 'unimind.dsh.student-confirmation.v1'
FEATURES = {'diagnostic': 'quiz.exam'}


def select_example(user, chat_context, arguments):
    """Choose a certified card for an applicable method using current task commitments."""
    from ai_assistant.services.facts import learning_diagnostics
    from ai_assistant.services.facts.learning_receipts import current_project
    from ai_assistant.services.state.sdtm.task_memory_store import preview

    project, _ = current_project(user, chat_context)
    if not learning_diagnostics.active(project.pk) or not has_learning_feature(user, 'quiz.exam'):
        raise PermissionDenied('当前账号无法读取学习任务。')
    payload = arguments['payload']
    task_id = serializers.UUIDField().run_validation(payload['task_id'])
    task_view = preview(project, user, task_id=task_id)['packet']
    method = next((entry for entry in task_view['public_methods'] if entry['method_id'] == payload['method_id']), None)
    if not method:
        raise ValidationError('公共方法当前不适用于该任务。')

    return learning_diagnostics.example_for_method(project, method)


class Conflict(APIException):
    status_code = 409
    default_detail = '该操作已提交其他内容，请刷新查看原结果。'


def check_feature(user, kind):
    if kind not in FEATURES or not has_learning_feature(user, FEATURES[kind]):
        raise PermissionDenied('当前账号无权执行此操作。')


def draft(user, kind, fields, source=None):
    check_feature(user, kind)
    identity = json.dumps([user.pk, kind, source, fields], sort_keys=True, ensure_ascii=False)
    request_id = str(uuid5(NAMESPACE_URL, identity) if source else uuid4())
    expires = int(time.time()) + DIAGNOSTIC_TIME_LIMIT_SECONDS
    claims = {**fields, 'user': user.pk, 'kind': kind, 'request_id': request_id,
              'scope': get_content_institution_id(user), 'source': source, 'expires_at': expires}
    return {**fields, 'kind': kind, 'request_id': request_id, 'expires_at': expires,
            'token': signing.dumps(claims, salt=SALT, compress=True)}


def prepare_diagnostic(user, source=None):
    check_feature(user, 'diagnostic')
    user.refresh_from_db(fields=['has_completed_initial_assessment'])
    if user.has_completed_initial_assessment:
        return {'already_completed': True, 'message': '已完成首次诊断，请到诊断页按规则重新评估。',
                'visual': {'type': 'data_card', 'payload': {'title': '诊断已完成', 'items': [],
                    'cta': {'label': '查看诊断与重新评估', 'link': '/diagnostic'}}}}
    questions = generate_diagnostic_questions(get_content_institution_id(user))
    if not questions:
        return {'error': '暂无可用诊断题，请联系管理员补充题库。'}
    payload = draft(user, 'diagnostic', {
        'question_ids': [row['id'] for row in questions],
        'versions': {str(row['id']): row['version'] for row in questions},
    }, source)
    payload.pop('question_ids')
    payload.pop('versions')
    payload.update(questions=questions, time_limit_seconds=DIAGNOSTIC_TIME_LIMIT_SECONDS)
    return {'question_count': len(questions), 'message': '诊断题已准备，请学生在卡片内自行作答并确认提交。',
            'visual': {'type': 'diagnostic_quiz', 'payload': payload}}


def load_claims(user, token):
    try:
        claims = signing.loads(token, salt=SALT, max_age=86400)
    except (signing.BadSignature, TypeError, ValueError):
        raise ValidationError('草稿已失效，请让小宇重新准备。') from None
    if claims.get('user') != user.pk:
        raise PermissionDenied('该草稿不属于当前账号。')
    check_feature(user, claims.get('kind'))
    if claims.get('scope') != get_content_institution_id(user):
        raise Conflict('内容范围已变化，请重新准备。')
    return claims


def confirm(user, data):
    if data.get('confirmed') is not True:
        raise ValidationError('请先核对内容并明确确认提交。')
    claims = load_claims(user, data.get('token'))
    kind = claims['kind']
    field = DiagnosticAnswerInput(data=data.get('answers'), many=True, allow_empty=False, max_length=10)
    field.is_valid(raise_exception=True)
    answers = field.validated_data
    ids = [row['question']['id'] for row in answers]
    if len(ids) != len(set(ids)) or set(ids) != set(claims['question_ids']):
        raise ValidationError('须提交本次诊断的全部题目，不能替换或重复题目。')
    values = {'answers': answers}
    fingerprint = hashlib.sha256(json.dumps([kind, values], sort_keys=True).encode()).hexdigest()
    with site_request_lock(user), quota_write_lock(), transaction.atomic():
        actor = get_user_model().objects.select_for_update().get(pk=user.pk)
        existing = DshSubmission.objects.filter(request_id=claims['request_id']).first()
        if existing:
            if existing.user_id != user.pk or existing.kind != kind or existing.fingerprint != fingerprint:
                raise Conflict()
            return existing.response
        if claims['expires_at'] < time.time():
            raise ValidationError('本次诊断或草稿已超时，请重新准备；未提交任何结果。')
        if claims.get('source'):
            # Conversation deletion revokes this row in the same transaction as the messages.
            source = AIUsageReservation.objects.select_for_update().filter(
                pk=claims['source'], user=user, status='succeeded').first()
            if not source or source.response.get('engine') not in ('dsh', 'ulr') or source.response.get('deleted'):
                raise Conflict('原提问未完成或已删除，请重新准备草稿。')
        if actor.has_completed_initial_assessment:
            raise Conflict('首次诊断已完成，请到诊断页重新评估。')
        versions = claims.get('versions', {})
        for row in answers:
            version = versions.get(str(row['question']['id']))
            if not version:
                raise Conflict('诊断卡片已失效，请让小宇重新准备。')
            row['question']['version'] = version
        results, scores = grade_diagnostic_answers(answers, user=user)
        initialize_memorix_from_diagnostic(actor, scores, results)
        actor.has_completed_initial_assessment = True
        actor.save(update_fields=['has_completed_initial_assessment'])
        result = {'kind': kind, 'total_score': sum(row['is_correct'] for row in results),
                  'total_questions': len(results), 'results': results}
        DshSubmission.objects.create(user=user, request_id=claims['request_id'], kind=kind,
                                     fingerprint=fingerprint, response=result)
        return result

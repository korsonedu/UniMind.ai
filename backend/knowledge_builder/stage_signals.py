"""Persist stage evidence, notes, and delayed recall for an owned project block."""
import hashlib
import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import serializers
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from ai_assistant.models import ConversationProject, ProjectLearningEvent
from ai_assistant.views_projects import project_block_reference
from core.authentication import CookieTokenAuthentication
from notes.auto_capture import capture_note
from notes.models import Note
from quizzes.memorix.optimizer import W_INIT_D
from quizzes.memorix.service import load_optimizer
from users.permissions import IsMember

from .micro_lesson_service import cached_citations_visible, collect_atom_alignments
from .models import AtomMicroLesson, BlockStepAtom
from .stage_progress import LESSON_EVENT, PASSIVE_STAGE_KINDS, PRACTICE_OPTIONS, REVIEW_EVENT, has_complete_lesson_evidence
from .stage_registry import normalize_cached_stages


PITFALL_EVENT = 'stage_pitfall'


class StageContextInput(serializers.Serializer):
    project_id = serializers.IntegerField(min_value=1)
    block_id = serializers.IntegerField(min_value=1)
    lesson_version = serializers.IntegerField(min_value=1)


class StageChoicesInput(serializers.Serializer):
    prediction_id = serializers.CharField(required=False, max_length=120)
    reason_id = serializers.CharField(required=False, max_length=120)
    transfer_option_id = serializers.CharField(required=False, max_length=120)
    trap_segment_id = serializers.CharField(required=False, max_length=120)
    preset_index = serializers.IntegerField(required=False, min_value=0)
    placements = serializers.DictField(child=serializers.CharField(max_length=120), required=False)
    answer_id = serializers.CharField(required=False, max_length=120)
    block_ids = serializers.ListField(child=serializers.CharField(max_length=120), max_length=8, required=False)


class StageSignalInput(StageContextInput):
    action = serializers.ChoiceField(choices=('start', 'explore', 'complete', 'pitfall', 'answer_review'))
    stage_index = serializers.IntegerField(required=False, min_value=0)
    stage_id = serializers.CharField(required=False, max_length=120)
    choices = StageChoicesInput(required=False)
    source = serializers.ChoiceField(choices=('reason', 'trap', 'answer', 'decoy'), required=False)
    item_id = serializers.CharField(required=False, max_length=120)
    option_id = serializers.CharField(required=False, max_length=120)
    placements = serializers.DictField(child=serializers.CharField(max_length=120), required=False)

    def validate(self, data):
        required = {'complete': {'choices'}, 'pitfall': {'source', 'item_id'}}.get(data['action'])
        if required is not None and (not required.issubset(data) or not {'stage_index', 'stage_id'}.intersection(data)):
            raise ValidationError('互动操作缺少必要的作答记录。')
        if data['action'] == 'answer_review' and ('option_id' in data) == ('placements' in data):
            raise ValidationError('请先提交本次闭卷复习的答案。')
        return data


def _request_key(*parts):
    payload = json.dumps(parts, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def _item(items, item_id):
    item = next((item for item in items if item['id'] == item_id), None)
    if item is None:
        raise ValidationError('所选项不在当前互动剧本中。')
    return item


def _verify_completion(stage, choices):
    kind = stage['kind']
    if kind == 'scenario_duel':
        prediction = _item(stage['options'], choices.get('prediction_id'))
        reason = _item(stage['reason_gate']['options'], choices.get('reason_id'))
        return {'prediction_id': prediction['id'], 'reason_id': reason['id'], 'verified': reason['is_correct']}
    if kind == 'spot_the_trap':
        transfer = _item(stage['transfer_check']['options'], choices.get('transfer_option_id'))
        segment = _item(stage['trap_passage']['segments'], choices.get('trap_segment_id'))
        if not transfer['is_correct'] or not segment['is_bug']:
            raise ValidationError('请先完成场景迁移并揪出错误。')
        return {'transfer_option_id': transfer['id'], 'trap_segment_id': segment['id'], 'verified': True}
    if kind == 'asset_sort':
        placements = choices.get('placements')
        if placements != {item['id']: item['target_bucket_id'] for item in stage['items']}:
            raise ValidationError('请先完成资产归类。')
        return {'placements': placements, 'verified': True}
    if kind == 'balance_sim':
        index = choices.get('preset_index')
        if index is None or index >= len(stage['presets']):
            raise ValidationError('请选择有效的仿真预设。')
        return {'preset_index': index, 'verified': False}
    if kind in PRACTICE_OPTIONS:
        answer = _item(stage[PRACTICE_OPTIONS[kind]], choices.get('answer_id'))
        if not answer['is_correct']:
            raise ValidationError('请先选出正确答案。')
        return {'answer_id': answer['id'], 'verified': True}
    if kind == 'feynman_skeleton':
        chosen = choices.get('block_ids', [])
        required = {block['id'] for block in stage['blocks'] if block['is_required']}
        if len(chosen) != len(required) or set(chosen) != required:
            raise ValidationError('请先拼出完整的答题骨架。')
        return {'block_ids': chosen, 'verified': True}
    if kind in PASSIVE_STAGE_KINDS and not choices:
        return {'verified': False}
    raise ValidationError('当前舞台没有可记录的检验。')


def _review_question(stages, evidence):
    # Prefer a retrieval question about transfer over the already revealed prediction.
    for kind in ('spot_the_trap', 'asset_sort', 'scenario_duel'):
        for index, stage in enumerate(stages):
            if stage['kind'] != kind or not evidence.get(str(index), {}).get('verified'):
                continue
            if kind == 'asset_sort':
                question = {
                    'kind': 'sort', 'prompt': stage['prompt'], 'buckets': stage['buckets'],
                    'items': [{key: item[key] for key in ('id', 'label')} for item in stage['items']],
                }
                return question, {item['id']: item['target_bucket_id'] for item in stage['items']}
            check = stage['transfer_check'] if kind == 'spot_the_trap' else stage['reason_gate']
            question = {
                'kind': 'choice',
                'prompt': check['prompt'] if kind == 'spot_the_trap' else check['question'],
                'options': [{key: option[key] for key in ('id', 'label')} for option in check['options']],
            }
            return question, next(option['id'] for option in check['options'] if option['is_correct'])
    return None


def _schedule_review(project, key, stages, evidence, now, context, citations):
    assessed = {'scenario_duel', 'spot_the_trap', 'asset_sort'}
    if any(str(index) not in evidence for index, stage in enumerate(stages) if stage['kind'] in assessed):
        return None
    if review := _review_question(stages, evidence):
        question, answer = review
        event, _ = project.learning_events.update_or_create(request_key=key, defaults={
            'kind': REVIEW_EVENT,
            'content': {
                **context, 'question': question, 'answer': answer, 'citations': citations,
                'scheduled_at': now.isoformat(), 'due_at': (now + timedelta(hours=72)).isoformat(),
            },
        })
        return event
    return None


def _answer_review(project, review, data, now):
    if review is None:
        raise ValidationError('闭卷复习尚未到期。')
    content = review.content
    if content.get('mastered_at'):
        return 'correct'
    if parse_datetime(content['due_at']) > now:
        raise ValidationError('闭卷复习尚未到期。')
    question = content['question']
    if question['kind'] == 'choice':
        answer = _item(question['options'], data.get('option_id'))['id']
    else:
        answer = data.get('placements')
        expected_items = {item['id'] for item in question['items']}
        bucket_ids = {bucket['id'] for bucket in question['buckets']}
        if not answer or answer.keys() != expected_items or not set(answer.values()).issubset(bucket_ids):
            raise ValidationError('请把本题资产放到相应货币层次。')
    correct = answer == content['answer']

    optimizer = load_optimizer(project.user_id)
    stability = content.get('stability', 3.0)
    difficulty = content.get('difficulty', float(optimizer.serving_weights()[W_INIT_D]))
    last_review = parse_datetime(content.get('last_review') or content['scheduled_at'])
    elapsed_days = max(0.0, (now - last_review).total_seconds() / 86400.0)
    retrievability = optimizer.predict_retrievability(stability, elapsed_days, use_ema=True)
    stability, difficulty = optimizer.update_stability(
        grade=3 if correct else 1, stability=stability, difficulty=difficulty,
        retrievability=retrievability, use_ema=True,
    )
    interval = max(1, round(optimizer.schedule_next_review(stability, difficulty, use_ema=True)))
    review.content = {
        **content, 'last_review': now.isoformat(), 'stability': stability, 'difficulty': difficulty,
        'mastered_at': now.isoformat() if correct else None,
        'due_at': (now + timedelta(days=interval)).isoformat(),
    }
    review.save(update_fields=['content'])
    return 'correct' if correct else 'incorrect'


def _pitfall_content(block, stage, source, item_id):
    if source == 'trap' and stage['kind'] == 'spot_the_trap':
        segment = _item(stage['trap_passage']['segments'], item_id)
        if segment['is_bug']:
            return (
                f'{block.code} · {block.short_title} · 抓虫排雷',
                f'易错说法：{segment["text"]}\n\n正确改法：{segment["fix_note"]}',
            )
    if source == 'reason' and stage['kind'] == 'scenario_duel':
        options = stage['reason_gate']['options']
        option = _item(options, item_id)
        if not option['is_correct']:
            correct = next(item for item in options if item['is_correct'])
            return (
                f'{block.code} · {option.get("misconception_tag") or block.short_title}',
                f'我当时选了：{option["label"]}\n\n正确原因：{correct["label"]}\n\n{stage["reveal"]["summary"]}',
            )
    if source == 'answer' and stage['kind'] in PRACTICE_OPTIONS:
        option = _item(stage[PRACTICE_OPTIONS[stage['kind']]], item_id)
        if not option['is_correct']:
            return (
                f'{block.code} · {option.get("misconception_tag") or option["label"]}',
                option['feedback'],
            )
    if source == 'decoy' and stage['kind'] == 'feynman_skeleton':
        decoy = _item(stage['blocks'], item_id)
        if not decoy['is_required']:
            return f'{block.code} · {decoy["text"]}', decoy.get('decoy_reason') or stage['model_answer_note']
    raise ValidationError('该选项没有对应的防坑记录。')


def _archive_pitfall(project, block, stage, source, item_id):
    title, body = _pitfall_content(block, stage, source, item_id)
    key = _request_key(PITFALL_EVENT, project.pk, block.pk, title, body)
    archive_pitfall(project, block.code, title, body, key)


@transaction.atomic
def archive_pitfall(project, block_code, title, body, key):
    if project.learning_events.filter(request_key=key).exists():
        return
    note, _ = capture_note(
        project.user, kind=Note.CaptureKind.PITFALL, title=title[:300], content=body,
        project_id=project.pk, block_code=block_code, dedupe_key=key,
    )
    ProjectLearningEvent.objects.get_or_create(request_key=key, defaults={
        'project': project, 'kind': PITFALL_EVENT, 'content': {'note_id': note.pk},
    })


def pitfall_archive(project):
    note_ids = project.learning_events.filter(kind=PITFALL_EVENT).values_list('content__note_id', flat=True)
    pitfalls = Note.objects.filter(user_id=project.user_id, pk__in=list(note_ids), deleted_at__isnull=True)
    return [{'id': note.pk, 'title': note.title, 'body': note.content} for note in pitfalls]


def _snapshot(project, review, now, outcome=None):
    response = {
        'pitfalls': pitfall_archive(project),
        'review_status': 'unscheduled', 'review_due_at': None,
    }
    if review is not None:
        content = review.content
        response['review_due_at'] = content['due_at']
        if content.get('mastered_at'):
            response['review_status'] = 'mastered'
        elif parse_datetime(content['due_at']) <= now:
            response.update(review_status='due', review_question=content['question'])
        else:
            response['review_status'] = 'scheduled'
    if outcome is not None:
        response['review_outcome'] = outcome
    return response


class AtomStageSignalView(APIView):
    authentication_classes = (CookieTokenAuthentication,)
    permission_classes = (IsMember,)

    @transaction.atomic
    def get(self, request, build_id, atom_id):
        return self._read_or_record(request, build_id, atom_id, StageContextInput(data=request.query_params))

    @transaction.atomic
    def post(self, request, build_id, atom_id):
        get_user_model().objects.select_for_update().only('pk').get(pk=request.user.pk)
        return self._read_or_record(request, build_id, atom_id, StageSignalInput(data=request.data))

    def _read_or_record(self, request, build_id, atom_id, serializer):
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        projects = ConversationProject.objects.filter(user=request.user)
        if request.method == 'POST':
            projects = projects.select_for_update()
        project = get_object_or_404(projects, pk=data['project_id'])
        block, stage_id, _ = project_block_reference(project, data['block_id'])
        if block.build_id != build_id:
            raise NotFound()
        assignment = get_object_or_404(
            BlockStepAtom.objects.select_related('atom'), step__block=block, atom_id=atom_id, atom__build_id=build_id,
        )
        # A shared build must be on the current project path or have an owned block session.
        if block.build.project_id != project.pk and not stage_id and not project.conversations.filter(
            user=request.user, knowledge_block_id=block.pk,
        ).exists():
            raise NotFound()
        lessons = AtomMicroLesson.objects.filter(build_id=build_id, atom_id=atom_id)
        if request.method == 'POST':
            lessons = lessons.select_for_update()
        version = data['lesson_version']
        lesson = lessons.filter(version=version, status=AtomMicroLesson.Status.READY).first()
        now = timezone.now()
        action = data.get('action')
        review_key = _request_key(REVIEW_EVENT, project.pk, block.pk, atom_id)
        interest = block.build.is_interest_learning
        if action == 'explore' and not interest:
            raise ValidationError('只有兴趣了解课程可以记录阅读进度。')
        if action == 'answer_review' and interest:
            raise ValidationError('兴趣了解课程没有定时复习。')
        review = None if interest else project.learning_events.filter(request_key=review_key).first()
        alignments = collect_atom_alignments(block.build, assignment.atom)
        if review is not None and not review.content.get('mastered_at') and not cached_citations_visible(review.content['citations'], alignments):
            review = None
        if lesson is None:
            if action != 'explore' and lessons.filter(version__gt=version).exists():
                # Late activity from a replaced script cannot grade the current stages.
                return Response(_snapshot(project, review, now))
            if not lessons.filter(status=AtomMicroLesson.Status.READY).exists():
                raise NotFound()
            raise ValidationError('微课版本已变化，请重新打开当前舞台。')
        if not cached_citations_visible(lesson.citations, alignments):
            raise NotFound()
        context = {'build_id': str(build_id), 'block_id': block.pk, 'atom_id': atom_id}
        key = _request_key(LESSON_EVENT, project.pk, block.pk, atom_id, version)
        lesson_event = {'kind': LESSON_EVENT, 'content': {**context, 'lesson_version': version, 'stages': {}}}
        if action == 'start':
            project.learning_events.get_or_create(request_key=key, defaults=lesson_event)
            return Response(_snapshot(project, review, now))
        script = normalize_cached_stages(lesson.stage_script)
        if action == 'explore':
            # Reading a non-interactive lesson counts only toward exploration, never mastery.
            if script and not script.get('prefer_micro_lesson_view'):
                raise ValidationError('请先完成本步互动。')
            event, _ = project.learning_events.get_or_create(request_key=key, defaults=lesson_event)
            if 'completed_at' not in event.content:
                event.content['completed_at'] = now.isoformat()
                event.save(update_fields=['content'])
            return Response(_snapshot(project, None, now))
        if not script:
            raise NotFound()
        stages = script['stages']
        outcome = None
        if action in ('complete', 'pitfall'):
            if requested_stage_id := data.get('stage_id'):
                index = next((idx for idx, stage in enumerate(stages) if stage.get('stage_id') == requested_stage_id), None)
                if index is None:
                    return Response(_snapshot(project, review, now))
            else:
                index = data['stage_index']
                if index >= len(stages):
                    raise ValidationError('舞台不在当前剧本中。')
            stage = stages[index]
            if action == 'pitfall':
                _archive_pitfall(project, block, stage, data['source'], data['item_id'])
            else:
                evidence = _verify_completion(stage, data['choices'])
                if stage['kind'] == 'spot_the_trap':
                    _archive_pitfall(project, block, stage, 'trap', evidence['trap_segment_id'])
                elif stage['kind'] == 'scenario_duel' and not evidence['verified']:
                    _archive_pitfall(project, block, stage, 'reason', evidence['reason_id'])
                event, _ = project.learning_events.get_or_create(request_key=key, defaults=lesson_event)
                stored_stages = event.content['stages']
                previous = stored_stages.get(str(index))
                changed = False
                if previous is None or not previous['verified'] and evidence['verified']:
                    stored_stages[str(index)] = evidence
                    changed = True
                if 'completed_at' not in event.content and has_complete_lesson_evidence(stages, stored_stages):
                    event.content['completed_at'] = now.isoformat()
                    changed = True
                if changed:
                    event.save(update_fields=['content'])
                if not interest and review is None:
                    review = _schedule_review(project, review_key, stages, stored_stages, now, context, lesson.citations)
        if action == 'answer_review':
            outcome = _answer_review(project, review, data, now)
        return Response(_snapshot(project, review, now, outcome))

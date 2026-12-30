import hashlib
import json
import logging
from pathlib import Path
from urllib.parse import quote

from django.db import transaction
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.response import Response
from rest_framework import serializers
from rest_framework.views import APIView

from ai_assistant.services.ulr_config import ulr_enabled
from core.analytics import record_event
from quizzes.ai_workflow import exam_answer_question_ids, validate_exam_answers
from quizzes.models import ExamAnswerFiles, ExamQuestionResult, PracticeReview, PracticeSubmission, QuizExam
from quizzes.services.exam_grading_state import can_resume_grading, exam_submission_complete, lock_grading_for_recovery
from quizzes.services.practice_results import (
    exam_history_items,
    exam_result_payload,
    exam_status_payload,
    question_snapshot,
    remaining_practice,
    validate_practice_card,
    versioned_question_snapshot,
)
from quizzes.services.task_dispatcher import dispatch_exam_grading
from users.views import IsMember

logger = logging.getLogger(__name__)


class SubmitExamView(APIView):
    permission_classes = [IsMember]

    def post(self, request):
        questions_data = request.data.get('answers', [])
        submission_id = request.data.get('submission_id')
        if submission_id:
            submission_id = serializers.UUIDField().run_validation(submission_id)
        task_id = request.data.get('learning_task_id')
        assistance = serializers.ChoiceField(choices=['independent', 'hint', 'guided', 'unknown']).run_validation(
            request.data.get('assistance', 'unknown'))
        questions = None
        requested_task = None
        if task_id:
            task_id = serializers.UUIDField().run_validation(task_id)
            if not submission_id:
                raise serializers.ValidationError('学习任务必须提供原始提交编号。')
            from ai_assistant.models import ProjectLearningTask
            requested_task = get_object_or_404(ProjectLearningTask, pk=task_id, project__user=request.user)
        from ai_assistant.services.facts.task_answers import answer_storage
        uploads = [(kind, file) for kind, files in request.FILES.lists() for file in files]
        manifest = []
        if requested_task and requested_task.definition:
            from ai_assistant.services.learning_tasks import personal_answers
            if uploads:
                questions_data = [{'question_id': 0, 'answer': request.data.get('answer', '')}]
            questions_data, manifest = personal_answers(questions_data, requested_task.definition, uploads)
        elif uploads:
            raise serializers.ValidationError('仅开放任务支持附件作答。')
        elif submission_id:
            # A saved receipt depends on the original answers, not the current question bank.
            exam_answer_question_ids(questions_data)
        else:
            questions = validate_exam_answers(request.user, questions_data, request=request)
        answers_hash = hashlib.sha256(json.dumps({
            **({'attachments': manifest} if manifest else {}),
            'kind': 'exam', 'answers': sorted([
                {'question_id': int(item['question_id']), 'answer': item.get('answer') or ''}
                for item in questions_data
            ], key=lambda item: item['question_id']),
        }, sort_keys=True).encode()).hexdigest()

        with answer_storage(uploads) as staged, transaction.atomic():
            task = None
            prepared = None
            if submission_id:
                request.user.__class__.objects.select_for_update().get(pk=request.user.pk)
                from ai_assistant.models import ProjectLearningTask
                from ai_assistant.services.learning_tasks import validate_task_submission
                if task_id:
                    task, questions = validate_task_submission(request.user, task_id, submission_id,
                                                               questions_data, assistance, request=request)
                    if task.definition != requested_task.definition:
                        raise serializers.ValidationError('任务要求发生变化，请重新打开任务。')
                elif ProjectLearningTask.objects.filter(pk=submission_id).exists():
                    raise serializers.ValidationError('请从原学习任务提交。')
                prior = PracticeSubmission.objects.filter(session_id=submission_id).first()
                if prior:
                    if prior.user_id != request.user.pk:
                        return Response({'error': '这组练习已提交，不能更换答案。'}, status=409)
                    binding = prior.response.get('ulr_practice') if isinstance(prior.response, dict) else None
                    if binding:
                        if task:
                            raise serializers.ValidationError('请从原练习卡提交。')
                        prepared = prior
                        questions = validate_practice_card(request.user, binding, questions_data, request)
                    else:
                        if prior.answers_hash != answers_hash:
                            return Response({'error': '这组练习已提交，不能更换答案。'}, status=409)
                        if task and task.exam_id != prior.response.get('exam_id'):
                            return Response({'error': '已有提交不能关联到另一个学习任务。'}, status=409)
                        return Response(prior.response, status=202)
                if task and task.exam_id:
                    return Response({'error': '学习任务已经提交。'}, status=409)
            positions = []
            if prepared:
                # Check the full card above, then grade only attempted questions.
                positions = [i for i, row in enumerate(questions_data, 1) if (row.get('answer') or '').strip()]
                continuation = remaining_practice(request.user, binding, questions, positions)
                questions_data = [questions_data[i - 1] for i in positions]
                questions = {int(row['question_id']): questions[int(row['question_id'])] for row in questions_data}
            if questions is None:
                questions = validate_exam_answers(request.user, questions_data, request=request, lock=ulr_enabled())
            from ai_assistant.services.language import request_language
            from quizzes.services.assessment_evidence import question_mastery_points
            points = question_mastery_points(questions.values())
            mastery_assistance = assistance if task or prepared else None
            if task and assistance in ('independent', 'hint'):
                from ai_assistant.services.facts.learning_diagnostics import excluded_tasks, read_sources
                if excluded_tasks(read_sources(task.project, [str(task.pk)])):
                    mastery_assistance = 'unknown'
            exam = QuizExam.objects.create(
                mastery_assistance=mastery_assistance,
                ui_language=request_language(request),
                user=request.user,
                status='pending',
                grading_queued_at=timezone.now(),
                requires_ulr=bool(prepared) or ulr_enabled(),
                total_questions=len(questions_data),
            )
            results = []
            for position, item in enumerate(questions_data, start=1):
                question = questions[int(item['question_id'])]
                if task:
                    snapshot = task.question_snapshot[str(item['question_id'])]
                elif exam.requires_ulr:
                    snapshot = versioned_question_snapshot(question, practice_card=bool(prepared))
                else:
                    snapshot = question_snapshot(question) | {'rubric': question.rubric}
                results.append(ExamQuestionResult(
                    exam=exam,
                    question=question if question.pk else None,
                    position=position,
                    user_answer=item.get('answer') or '',
                    answer_manifest=manifest,
                    score=0,
                    max_score=question.get_max_score(),
                    status='pending',
                    question_snapshot=snapshot,
                    mastery_knowledge_point_ids=points.get(question.pk, []),
                ))
            ExamQuestionResult.objects.bulk_create(results)
            if uploads:
                staged.result = results[0]
                staged.save(force_insert=True)
                transaction.on_commit(staged.files.clear)
            response = {'status': 'processing', 'exam_id': exam.id, 'total_questions': len(questions_data)}
            if prepared:
                if continuation:
                    response['continuation'] = continuation
                response['practice_positions'] = positions
                response['assistance'] = assistance
                prepared.answers_hash = answers_hash
                prepared.response = response
                prepared.save(update_fields=['answers_hash', 'response'])
            elif submission_id:
                PracticeSubmission.objects.create(user=request.user, session_id=submission_id,
                    answers_hash=answers_hash, response=response)
            if task:
                task.exam = exam
                task.assistance = assistance
                task.save(update_fields=['exam', 'assistance'])
            transaction.on_commit(
                lambda: dispatch_exam_grading(request.user.id, exam.id)
            )

        record_event('quiz_attempt', user=request.user, properties={
            'exam_id': exam.id,
            'question_count': len(questions_data),
        })

        return Response(response, status=202)


class ExamDetailView(APIView):
    """Return the full review payload for one exam owned by the current user."""

    permission_classes = [IsMember]

    def get(self, request, pk):
        exam = get_object_or_404(QuizExam, pk=pk, user=request.user)
        payload = exam_result_payload(exam)
        for item in payload['results']:
            if item['status'] != 'graded' or item['is_correct']:
                continue
            metadata = item['error_metadata']
            diagnosis = metadata.get('misconception_diagnosis') if isinstance(metadata, dict) else None
            if isinstance(diagnosis, dict):
                for key in ('misconception_name', 'error_operation'):
                    label = diagnosis.get(key)
                    if isinstance(label, str) and label.strip():
                        item['misconception_label'] = label.strip()
                        break
        return Response(payload)


class ExamAnswerFileView(APIView):
    permission_classes = [IsMember]

    def get(self, request, pk, index):
        submission = get_object_or_404(ExamAnswerFiles.objects.select_related('result'), result__exam_id=pk,
            result__exam__user=request.user, result__exam__learning_task__project__user=request.user)
        if index >= len(submission.files):
            raise Http404
        entry = submission.result.answer_manifest[index]
        response = FileResponse(default_storage.open(submission.files[index], 'rb'), as_attachment=True, filename=entry['name'])
        if entry['kind'] == 'document':
            response['Content-Type'] = 'application/octet-stream'
        elif entry['kind'] == 'audio' and Path(entry['name']).suffix.lower() in ('.webm', '.mp4'):
            response['Content-Type'] = 'audio/' + Path(entry['name']).suffix[1:].lower()
        response['X-Answer-Name'] = quote(entry['name'], safe='')
        response['Cache-Control'] = 'private, no-store'
        return response


class ExamSubmissionView(APIView):
    permission_classes = [IsMember]

    def get(self, request, submission_id):
        submission = get_object_or_404(PracticeSubmission, user=request.user, session_id=submission_id)
        saved = submission.response if isinstance(submission.response, dict) else {}
        exam = get_object_or_404(QuizExam, user=request.user, pk=saved.get('exam_id'))
        task = getattr(exam, 'learning_task', None)
        positions = saved.get('practice_positions')
        return Response({'exam_id': exam.pk, 'continuation': saved.get('continuation'),
                         'assistance': task.assistance if task else saved.get('assistance'), 'answers': [
            {'position': positions[item.position - 1] if positions else item.position, 'answer': item.user_answer}
            for item in exam.results.order_by('position', 'id')
        ]})

    @transaction.atomic
    def patch(self, request, submission_id):
        receipt = get_object_or_404(PracticeSubmission.objects.select_for_update(), user=request.user, session_id=submission_id)
        exam = get_object_or_404(QuizExam.objects.select_for_update(), user=request.user,
                                 pk=receipt.response.get('exam_id'), status__in=['completed', 'partial'])
        task = getattr(exam, 'learning_task', None)
        if not receipt.response.get('practice_positions') and not (task and task.project.user_id == request.user.pk):
            raise serializers.ValidationError('请从原随堂练习或学习任务进入。')
        if 'assistance' in request.data:
            value = serializers.ChoiceField(choices=['independent', 'hint', 'guided', 'unknown']).run_validation(request.data['assistance'])
            previous = task.assistance if task else receipt.response.get('assistance', 'unknown')
            if value != previous:
                receipt.response.setdefault('assistance_history', []).append({'previous': previous, 'at': timezone.now().isoformat()})
                receipt.response['assistance'] = value
                receipt.save(update_fields=['response'])
                # A retrospective declaration alone cannot certify independent performance.
                exam.mastery_assistance = value if value in ('unknown', 'guided') else 'unknown'
                exam.save(update_fields=['mastery_assistance'])
                if task:
                    from ai_assistant.services.facts.learning_tasks import sync_task_result
                    task.assistance = value
                    task.save(update_fields=['assistance'])
                    for result in exam.results.filter(status='graded'):
                        sync_task_result(result, corrected=True)
            return Response({'assistance': value})
        position = serializers.IntegerField(min_value=1).run_validation(request.data.get('position'))
        reason = serializers.CharField(max_length=1000).run_validation(request.data.get('reason'))
        result = get_object_or_404(exam.results, status='graded', position=position)
        review, created = PracticeReview.objects.get_or_create(result=result, defaults={
            'reason': reason, 'original_score': result.score, 'original_feedback': result.feedback})
        return Response({'reviewed': bool(review.reviewed_at)}, status=201 if created else 200)


class ExamStatusView(APIView):
    permission_classes = [IsMember]

    def get(self, request, pk):
        exam = get_object_or_404(QuizExam, pk=pk, user=request.user)
        return Response(exam_status_payload(exam))


class ExamListView(APIView):
    permission_classes = [IsMember]

    def get(self, request):
        limit = request.query_params.get('limit', 20)
        return Response({'items': exam_history_items(request.user, limit)})


class ExamRetryView(APIView):
    permission_classes = [IsMember]

    @transaction.atomic
    def post(self, request, pk):
        exam = get_object_or_404(QuizExam.objects.select_for_update(), pk=pk, user=request.user)
        if exam.status in ('pending', 'grading'):
            if not can_resume_grading(exam) or not lock_grading_for_recovery(exam):
                return Response(exam_status_payload(exam))
            # Continue the interrupted attempt, preserving both settled and explicitly failed results.
            return self._enqueue(exam)

        ulr_terminal = exam.requires_ulr and exam.status in ('failed', 'partial')
        retryable = exam.results.filter(status='failed')
        question_id = request.data.get('question_id')
        if question_id not in (None, ''):
            try:
                question_id = int(question_id)
            except (TypeError, ValueError):
                return Response({'error': '题目 ID 无效'}, status=400)
            task = getattr(exam, 'learning_task', None)
            retryable = (retryable.filter(question__isnull=True) if question_id == 0 and task and task.definition
                         else retryable.filter(question_id=question_id))
        elif ulr_terminal:
            retryable = exam.results.filter(status__in=('failed', 'pending'))

        if ulr_terminal and not exam_submission_complete(exam.total_questions, exam.results.count()):
            return Response(exam_status_payload(exam))
        if not retryable.exists():
            return Response(exam_status_payload(exam))

        retryable.filter(status='failed').update(status='pending', error_metadata={}, graded_at=None)
        return self._enqueue(exam)

    @staticmethod
    def _enqueue(exam):
        exam.status = 'grading'
        exam.grading_queued_at = timezone.now()
        exam.started_at = None
        exam.last_error = ''
        exam.grading_completed_at = None
        exam.notified_at = None
        exam.save(update_fields=['status', 'grading_queued_at', 'started_at', 'last_error', 'grading_completed_at', 'notified_at'])
        transaction.on_commit(
            lambda: dispatch_exam_grading(exam.user_id, exam.id)
        )

        return Response(exam_status_payload(exam), status=202)

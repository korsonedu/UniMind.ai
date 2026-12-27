import json
from uuid import uuid4

from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.http import content_disposition_header
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from .models import WorkbenchReceipt, WORKBENCH_FIGURE_PREFIX, ProjectQuestionBank, ProjectQuestionProgress
from .serializers_workbench_qbank import (
    ProjectQuestionAnswerSerializer, ProjectQuestionBankCreateSerializer, ProjectQuestionBankPatchSerializer,
    ProjectQuestionBankSummarySerializer, ProjectQuestionExamSerializer, ProjectQuestionExamSubmitSerializer,
    ProjectQuestionItemDetailSerializer, ProjectQuestionItemPatchSerializer,
)
from .services.runtime.workbench_question_bank import (
    dispatch_question_bank_digitization, question_bank_can_retry, ready_sources,
)
from .services.runtime.workbench_question_practice import (
    export_question_bank, grade_question_item, submit_question_bank_exam,
)
from .views_workbench import ProjectStudioView
from .workbench_receipts import operation


def _summaries(banks, user):
    owned = Q(progress_records__user=user)
    return banks.annotate(
        answered_count=Count('progress_records', filter=owned & Q(progress_records__attempt_count__gt=0)),
        correct_count=Count('progress_records', filter=owned & Q(progress_records__is_correct=True)),
        wrong_count=Count('progress_records', filter=owned & Q(progress_records__is_correct=False)),
        favorite_count=Count('progress_records', filter=owned & Q(progress_records__is_favorite=True)),
    )


class ProjectQuestionBankView(ProjectStudioView):
    def banks(self, pk):
        project = self.get_project(pk)
        return project.question_banks.filter(user=self.request.user)

    def get_bank(self, pk, bank_id, *, for_update=False):
        banks = self.banks(pk)
        if for_update:
            banks = banks.select_for_update()
        return get_object_or_404(banks, pk=bank_id)

    def summary(self, bank):
        bank = _summaries(ProjectQuestionBank.objects.filter(pk=bank.pk), self.request.user).get()
        return ProjectQuestionBankSummarySerializer(bank).data

    def serialize_items(self, bank, items, *, many=False):
        ids = [item.pk for item in items] if many else [items.pk]
        progress = {
            record.item_id: record for record in bank.progress_records.filter(user=self.request.user, item_id__in=ids)
        }
        return ProjectQuestionItemDetailSerializer(
            items, many=many, context={'progress': progress, 'project_id': bank.project_id},
        ).data


class ProjectQuestionBankListView(ProjectQuestionBankView):
    def get(self, request, pk):
        banks = _summaries(self.banks(pk), request.user)
        return Response({'project_id': pk, 'banks': ProjectQuestionBankSummarySerializer(banks, many=True).data})

    def post(self, request, pk):
        project = self.get_project(pk)
        payload = ProjectQuestionBankCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        bank = ProjectQuestionBank(project=project, user=request.user, **data)
        sources = ready_sources(bank)
        if (set(bank.source_ids) | set(bank.answer_source_ids)) - sources.keys():
            raise ValidationError('请选择当前项目中已就绪的资料。')

        if 'title' not in data:
            bank.title = f'{sources[bank.source_ids[0]].title} · 题库'[:240]
        bank.save()
        dispatch_question_bank_digitization(bank)
        return Response(self.summary(bank), status=status.HTTP_201_CREATED)


class ProjectQuestionBankDetailView(ProjectQuestionBankView):
    def get(self, request, pk, bank_id):
        bank = self.get_bank(pk, bank_id)
        return Response({
            **self.summary(bank),
            'items': self.serialize_items(bank, list(bank.items.all()), many=True),
            'recent_exams': ProjectQuestionExamSerializer(bank.exam_attempts.filter(user=request.user).select_related('paper')[:5], many=True).data,
        })

    def patch(self, request, pk, bank_id):
        with transaction.atomic():
            bank = self.get_bank(pk, bank_id, for_update=True)
            payload = ProjectQuestionBankPatchSerializer(data=request.data)
            payload.is_valid(raise_exception=True)
            data = payload.validated_data
            fields = []
            if 'title' in data:
                bank.title = data['title']
                fields.append('title')
            action = data.get('action')
            if action == 'retry':
                if not question_bank_can_retry(bank):
                    raise ValidationError('仅可重试部分完成、失败或中断的题库。')
                bank.metadata.pop('requeued', None)
                fields.append('metadata')
                bank.status = ProjectQuestionBank.Status.PENDING
                bank.error_message = ''
                bank.total_units = bank.processed_units = 0
                fields.extend(('status', 'error_message', 'total_units', 'processed_units'))
            elif action == 'reset_progress':
                from core.analytics import record_personal_practice
                bank.metadata['progress_version'] = uuid4().hex
                fields.append('metadata')
                item_ids = [str(i) for i in bank.items.values_list('pk', flat=True)]
                WorkbenchReceipt.objects.filter(project=bank.project, result__item_id__in=item_ids).update(result={'reset': True})
                for attempt in bank.exam_attempts.filter(user=request.user).iterator():
                    record_personal_practice(request.user, attempt.results, paper=True, occurred_at=attempt.created_at)
                bank.progress_records.filter(user=request.user).delete()
                bank.exam_attempts.filter(user=request.user).delete()
                bank.papers.all().delete()
                bank.archived_figures.all().delete()
            if fields:
                bank.save(update_fields=[*fields, 'updated_at'])
            if action == 'retry':
                dispatch_question_bank_digitization(bank)
        return Response(self.summary(bank))

    def delete(self, request, pk, bank_id):
        with transaction.atomic():
            self.get_bank(pk, bank_id, for_update=True).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProjectQuestionItemView(ProjectQuestionBankView):
    def patch(self, request, pk, bank_id, item_id):
        with transaction.atomic():
            bank = self.get_bank(pk, bank_id, for_update=True)
            item = get_object_or_404(bank.items, pk=item_id)
            payload = ProjectQuestionItemPatchSerializer(item, data=request.data, partial=True)
            payload.is_valid(raise_exception=True)
            content = dict(payload.validated_data)
            progress_fields = {field: content.pop(field) for field in ('is_favorite', 'user_note') if field in content}
            if progress_fields:
                ProjectQuestionProgress.objects.update_or_create(
                    user=request.user, bank=bank, item=item, defaults=progress_fields,
                )
            if content:
                scoring = {'correct_answer', 'prompt', 'material_stem', 'options', 'rubric', 'question_type'}
                if any(getattr(item, key) != content[key] for key in scoring & content.keys()):
                    item.progress_records.filter(user=request.user).update(
                        is_correct=None, last_score=None, last_grading_method='', last_feedback='', last_answer=None)
                for field, value in content.items():
                    setattr(item, field, value)
                if 'correct_answer' in content:
                    item.has_official_answer = item.correct_answer is not None
                item.is_edited = True
                item.save()
            return Response(self.serialize_items(bank, item))

    def delete(self, request, pk, bank_id, item_id):
        with transaction.atomic():
            bank = self.get_bank(pk, bank_id, for_update=True)
            item = get_object_or_404(bank.items, pk=item_id)
            if item.source_id and item.figure_image and any(
                    row['id'] == str(item.pk) and row.get('figure_url')
                    for paper in bank.papers.iterator() for row in paper.items):
                bank.archived_figures.create(pk=item.pk, source_id=item.source_id, figure_image=item.figure_image.name)
                item.figure_image = None
            item.delete()
            bank.question_count = bank.items.count()
            bank.save(update_fields=['question_count', 'updated_at'])
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProjectQuestionItemAnswerView(ProjectQuestionBankView):
    def post(self, request, pk, bank_id, item_id):
        bank = self.get_bank(pk, bank_id)
        item = get_object_or_404(bank.items, pk=item_id)
        payload = ProjectQuestionAnswerSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        with operation(request, pk) as receipt:
            if receipt and receipt.result:
                if receipt.result.get('reset'):
                    raise ValidationError('题库进度已重置，请重新作答。')
                return Response(receipt.result)
            return Response(grade_question_item(request.user, item, bank=bank, receipt=receipt, **payload.validated_data))


class ProjectQuestionItemFigureView(ProjectQuestionBankView):
    def get(self, request, pk, bank_id, item_id):
        bank = self.get_bank(pk, bank_id)
        item = bank.items.filter(pk=item_id).first() or get_object_or_404(bank.archived_figures, pk=item_id)
        figure = item.figure_image
        if item.source_id is None or not figure or not figure.name.startswith(f'{WORKBENCH_FIGURE_PREFIX}{bank.pk}/'):
            raise Http404
        try:
            file = figure.open('rb')
        except FileNotFoundError as exc:
            raise Http404 from exc
        response = FileResponse(file, content_type='image/png')
        response['X-Content-Type-Options'] = 'nosniff'
        response['Cache-Control'] = 'private, no-store'
        return response


class ProjectQuestionBankExamView(ProjectQuestionBankView):
    def get(self, request, pk, bank_id):
        bank = self.get_bank(pk, bank_id)
        paper_id = ProjectQuestionExamSubmitSerializer().fields['paper_id'].run_validation(request.query_params.get('paper_id'))
        paper = bank.papers.filter(pk=paper_id).first()
        if not paper:
            return Response({'paper': None})
        attempt = getattr(paper, 'attempt', None)
        if attempt:
            return Response({'attempt': ProjectQuestionExamSerializer(attempt).data})
        return Response({'paper': {'id': str(paper.pk), 'items': paper.items}})

    def post(self, request, pk, bank_id):
        bank = self.get_bank(pk, bank_id)
        if request.data.get('start_exam') is True:
            with transaction.atomic():
                bank = self.get_bank(pk, bank_id, for_update=True)
                items = self.serialize_items(bank, list(bank.items.all()), many=True)
                if not items:
                    raise ValidationError('题库暂无题目。')
                paper = bank.papers.create(items=json.loads(JSONRenderer().render(items)))
            return Response({'id': str(paper.pk), 'items': items})
        payload = ProjectQuestionExamSubmitSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        with operation(request, pk) as receipt:
            if receipt and receipt.result:
                attempt = get_object_or_404(bank.exam_attempts, pk=receipt.result['id'], user=request.user)
            else:
                attempt = submit_question_bank_exam(request.user, bank, receipt=receipt, **payload.validated_data)
        return Response(ProjectQuestionExamSerializer(attempt).data, status=status.HTTP_201_CREATED)


class ProjectQuestionBankExportView(ProjectQuestionBankView):
    renderer_classes = [JSONRenderer]

    def perform_content_negotiation(self, request, force=False):
        # The format query parameter selects an attachment, independent of DRF renderers.
        renderer = self.get_renderers()[0]
        return renderer, renderer.media_type

    def get(self, request, pk, bank_id):
        bank = self.get_bank(pk, bank_id)
        fmt = request.query_params.get('format', 'json')
        if fmt not in ('json', 'markdown'):
            raise ValidationError({'format': '请选择 json 或 markdown。'})
        exported = export_question_bank(bank, fmt)
        if fmt == 'json':
            response = JsonResponse(exported, json_dumps_params={'ensure_ascii': False, 'allow_nan': False})
            suffix = 'json'
        else:
            response = HttpResponse(exported, content_type='text/markdown; charset=utf-8')
            suffix = 'md'
        filename = f'{bank.title}.{suffix}'.replace('\r', ' ').replace('\n', ' ')
        response['Content-Disposition'] = content_disposition_header(True, filename)
        return response

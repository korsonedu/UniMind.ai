import re

from django.urls import reverse
from rest_framework import serializers

from .models import ProjectQuestionBank, ProjectQuestionExamAttempt, ProjectQuestionItem, ProjectQuestionProgress
from .services.runtime.workbench_question_practice import normalize_reference_answer, option_key


class ProjectQuestionProgressSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProjectQuestionProgress
        fields = (
            'last_answer', 'is_correct', 'last_score', 'last_feedback', 'last_grading_method',
            'attempt_count', 'wrong_count', 'is_favorite', 'user_note', 'last_answered_at',
        )
        read_only_fields = fields


class ProjectQuestionBankSummarySerializer(serializers.ModelSerializer):
    def to_representation(self, bank):
        from .services.runtime.workbench_question_bank import question_bank_can_retry
        data = super().to_representation(bank)
        if bank.status in ('pending', 'processing') and question_bank_can_retry(bank):
            data.update(status='partial' if bank.question_count else 'failed', error_message='任务中断，可从上次进度继续。')
        return data

    answered_count = serializers.IntegerField()
    correct_count = serializers.IntegerField()
    wrong_count = serializers.IntegerField()
    favorite_count = serializers.IntegerField()

    class Meta:
        model = ProjectQuestionBank
        fields = (
            'id', 'project_id', 'title', 'status', 'error_message', 'source_ids', 'answer_source_ids', 'total_units',
            'processed_units', 'platform_calls', 'question_count', 'answered_count', 'correct_count', 'wrong_count', 'favorite_count',
            'schema_version', 'metadata', 'created_at', 'updated_at',
        )
        read_only_fields = fields


class ProjectQuestionItemDetailSerializer(serializers.ModelSerializer):
    figure_url = serializers.SerializerMethodField()
    progress = serializers.SerializerMethodField()

    class Meta:
        model = ProjectQuestionItem
        fields = (
            'id', 'order_index', 'number_label', 'section_title', 'question_type', 'material_stem', 'prompt',
            'options', 'correct_answer', 'has_official_answer', 'explanation', 'rubric', 'has_figure',
            'figure_url', 'figure_caption', 'source_id', 'source_chunk_id', 'source_page', 'source_locator',
            'source_quote', 'confidence', 'is_edited', 'progress',
        )
        read_only_fields = fields

    def get_figure_url(self, item):
        if item.figure_image:
            return reverse('project-question-item-figure', kwargs={
                'pk': self.context['project_id'], 'bank_id': item.bank_id, 'item_id': item.pk,
            })
        return None

    def get_progress(self, item):
        progress = self.context['progress'].get(item.pk, ProjectQuestionProgress())
        return ProjectQuestionProgressSerializer(progress).data


class ProjectQuestionExamSerializer(serializers.ModelSerializer):
    items = serializers.JSONField(source='paper.items', default=None)

    class Meta:
        model = ProjectQuestionExamAttempt
        fields = (
            'id', 'duration_seconds', 'score', 'max_score', 'correct_count', 'answered_count', 'total_count',
            'results', 'created_at', 'items', 'platform_calls',
        )
        read_only_fields = fields


class ProjectQuestionBankCreateSerializer(serializers.Serializer):
    source_ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=False)
    answer_source_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    title = serializers.CharField(max_length=240, required=False)

    def validate_source_ids(self, values):
        return list(dict.fromkeys(map(str, values)))

    def validate_answer_source_ids(self, values):
        return self.validate_source_ids(values)


class ProjectQuestionBankPatchSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=240, required=False)
    action = serializers.ChoiceField(choices=('retry', 'reset_progress'), required=False)


class QuestionAnswerField(serializers.JSONField):
    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if isinstance(value, str) or (isinstance(value, list) and all(isinstance(part, str) for part in value)):
            return value
        raise serializers.ValidationError('答案须为文本或文本数组。')


class ProjectQuestionAnswerSerializer(serializers.Serializer):
    answer = QuestionAnswerField(allow_null=True)
    self_correct = serializers.BooleanField(required=False)


class _ExamAnswerSerializer(serializers.Serializer):
    item_id = serializers.UUIDField()
    answer = QuestionAnswerField()


class ProjectQuestionExamSubmitSerializer(serializers.Serializer):
    paper_id = serializers.UUIDField(required=False)
    duration_seconds = serializers.IntegerField(min_value=0, max_value=2_147_483_647)
    answers = _ExamAnswerSerializer(many=True)

    def validate_answers(self, values):
        answers = {row['item_id']: row['answer'] for row in values}
        if len(answers) != len(values):
            raise serializers.ValidationError('每道题只能提交一次答案。')
        return answers


class _OptionSerializer(serializers.Serializer):
    key = serializers.CharField(max_length=4)
    text = serializers.CharField()

    def validate_key(self, value):
        key = option_key(value)
        if not re.fullmatch('[A-Z]', key):
            raise serializers.ValidationError('选项编号须为 A 到 Z 中的一个字母。')
        return key


class ProjectQuestionItemPatchSerializer(serializers.Serializer):
    is_favorite = serializers.BooleanField(required=False)
    user_note = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)
    prompt = serializers.CharField(required=False)
    material_stem = serializers.CharField(required=False, allow_blank=True)
    question_type = serializers.ChoiceField(choices=ProjectQuestionItem.Type.choices, required=False)
    options = _OptionSerializer(many=True, max_length=26, required=False)
    correct_answer = QuestionAnswerField(required=False, allow_null=True)
    explanation = serializers.CharField(required=False, allow_blank=True)
    section_title = serializers.CharField(max_length=200, required=False, allow_blank=True)
    number_label = serializers.CharField(max_length=40, required=False, allow_blank=True)

    def validate_options(self, options):
        if len({option['key'] for option in options}) != len(options):
            raise serializers.ValidationError('选项编号不能重复。')
        return options

    def validate(self, attrs):
        if {'correct_answer', 'options', 'question_type'} & attrs.keys():
            item = self.instance
            answer = attrs.get('correct_answer', item.correct_answer)
            if answer is not None:
                normalized = normalize_reference_answer(
                    attrs.get('question_type', item.question_type), answer, attrs.get('options', item.options),
                )
                if normalized is None:
                    raise serializers.ValidationError({'correct_answer': '请提供与题型和选项相符的答案，或设为空。'})
                attrs['correct_answer'] = normalized
        return attrs

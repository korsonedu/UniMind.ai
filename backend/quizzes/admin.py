from django import forms
from django.contrib import admin
from core.admin_base import InstitutionContentAdmin, PlatformModelAdmin, ReadOnlyPlatformAdmin
from .models import (KnowledgePoint, Question, QuizAttempt, UserQuestionStatus, QuizExam, ExamQuestionResult, PracticeReview,
                     KnowledgeEdge, ContentPipelineTask, PromptTemplateVersion, MemorixFieldConfig,
                     MisconceptionCatalog, QuestionDistractorDiagnosis, MarketplaceListing, StudentHealthSnapshot)

@admin.register(KnowledgePoint)
class KnowledgePointAdmin(InstitutionContentAdmin):
    list_display = ('get_tree_name', 'code', 'level', 'institution', 'order', 'created_at')
    list_filter = ('institution', 'level', 'prefix_category')
    search_fields = ('name', 'code', 'description')
    ordering = ('id',)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        from .views_knowledge import _invalidate_tree_cache
        _invalidate_tree_cache(obj)

    def delete_model(self, request, obj):
        from .views_knowledge import _invalidate_tree_cache
        _invalidate_tree_cache(obj)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        from .views_knowledge import _invalidate_tree_cache
        for obj in queryset:
            _invalidate_tree_cache(obj)
        super().delete_queryset(request, queryset)

    def get_tree_name(self, obj):
        indent_map = {'sub': '', 'ch': '— ', 'sec': '—— ', 'kp': '——— '}
        indent = indent_map.get(obj.level, '')
        return f"{indent}{obj.name}"
    get_tree_name.short_description = '知识点名称(树状)'


@admin.register(Question)
class QuestionAdmin(InstitutionContentAdmin):
    list_display = ('id', 'text', 'q_type', 'difficulty_level', 'knowledge_point', 'created_at')
    list_filter = ('q_type', 'difficulty_level', 'knowledge_point__prefix_category')
    search_fields = ('text', 'knowledge_point__name', 'knowledge_point__code')
    raw_id_fields = ('knowledge_point',)


@admin.register(MisconceptionCatalog)
class MisconceptionCatalogAdmin(PlatformModelAdmin):
    list_display = ('code', 'name', 'subject', 'topic', 'is_active')
    list_filter = ('subject', 'is_active')
    search_fields = ('code', 'name', 'topic')


@admin.register(QuestionDistractorDiagnosis)
class QuestionDistractorDiagnosisAdmin(PlatformModelAdmin):
    list_display = ('question_id', 'option_key', 'misconception_code', 'catalog_match', 'confidence', 'updated_at')
    list_filter = ('catalog_match', 'confidence')
    search_fields = ('misconception_code', 'catalog_fingerprint')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


# 注册其他模型
admin.site.register([QuizAttempt, UserQuestionStatus, QuizExam, ExamQuestionResult], PlatformModelAdmin)


class PracticeReviewForm(forms.ModelForm):
    class Meta:
        model = PracticeReview
        fields = ('score', 'feedback')

    def clean_score(self):
        score = self.cleaned_data['score']
        if score is None or not 0 <= score <= self.instance.result.max_score:
            raise forms.ValidationError('复核分数必须在零分与本题满分之间。')
        return score


@admin.register(PracticeReview)
class PracticeReviewAdmin(PlatformModelAdmin):
    form = PracticeReviewForm
    list_display = ('id', 'requested_at', 'original_score', 'score', 'reviewed_at')
    list_filter = (('reviewed_at', admin.EmptyFieldListFilter),)
    readonly_fields = ('result', 'question', 'answer', 'reason', 'original_score', 'original_feedback', 'requested_at', 'reviewer', 'reviewed_at')

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and not (obj and obj.reviewed_at)

    @admin.display(description='题目和评分依据')
    def question(self, obj):
        return obj.result.question_snapshot

    @admin.display(description='原答')
    def answer(self, obj):
        return obj.result.user_answer

    def save_model(self, request, obj, form, change):
        from .services.practice_results import confirm_review
        confirm_review(obj, request.user)


@admin.register(ContentPipelineTask, PromptTemplateVersion)
class HistoricalTeachingRecordAdmin(PlatformModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(StudentHealthSnapshot)
class HistoricalStudentHealthAdmin(ReadOnlyPlatformAdmin):
    list_display = ('user', 'institution', 'score', 'level', 'snapshot_date')


@admin.register(MarketplaceListing)
class MarketplaceListingAdmin(ReadOnlyPlatformAdmin):
    list_display = ('title', 'publisher', 'license_type', 'status')
    search_fields = ('title',)

    def get_queryset(self, request):
        return super().get_queryset(request).filter(publisher__isnull=True)

    def has_module_permission(self, request):
        return False


@admin.register(KnowledgeEdge)
class KnowledgeEdgeAdmin(InstitutionContentAdmin):
    institution_lookup = 'source__institution'
    list_display = ('source', 'target', 'edge_type', 'weight', 'is_active')
    list_filter = ('edge_type', 'is_active')
    autocomplete_fields = ('source', 'target')
    search_fields = ('source__name', 'target__name')


@admin.register(MemorixFieldConfig)
class MemorixFieldConfigAdmin(InstitutionContentAdmin):
    list_display = ('institution', 'decay', 'beta_e', 'beta_a', 'eta')
    readonly_fields = ('brier_score', 'reviews_evaluated', 'last_evaluated_at', 'perturbation_param',
                       'perturbation_multiplier', 'perturbation_brier_before', 'perturbation_original_value',
                       'last_perturbed_at', 'perturbation_history', 'created_at', 'updated_at')

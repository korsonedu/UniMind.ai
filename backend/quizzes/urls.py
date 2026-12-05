from django.urls import path
from .views_question import (
    QuestionListView, QuestionDetailView,
    AdminQuestionListView,
)
from .views_exam import (
    SubmitExamView, ExamDetailView, ExamStatusView, ExamListView, ExamRetryView, ExamSubmissionView,
)
from .views_memorix import (
    ToggleFavoriteView, ToggleMasteredView, QuizStatsView,
    WrongQuestionInsightsView,
)
from .views_knowledge import (
    KnowledgePointListView, KnowledgePointDetailView,
    KnowledgePointImportMDView, KnowledgePointExportMDView,
    KnowledgePointSubjectsView,
)
from .views_admin import (
    AdminContentPipelineTaskListView, AdminContentPipelineMetricsView,
    AdminContentPipelineTaskDetailView,
    AdminPromptTemplateListView, AdminPromptTemplateDetailView,
)
from .views_knowledge_edge import (
    KnowledgeEdgeListCreateView, KnowledgeEdgeDetailView,
    KnowledgeEdgeBulkCreateView,
)

urlpatterns = [
    path('questions/', QuestionListView.as_view(), name='question-list'),
    path('questions/<int:pk>/', QuestionDetailView.as_view(), name='question-detail'),
    path('submit-exam/', SubmitExamView.as_view(), name='quiz-submit-exam'),
    path('submissions/<uuid:submission_id>/', ExamSubmissionView.as_view(), name='exam-submission'),
    path('exams/', ExamListView.as_view(), name='exam-list'),
    path('exams/<int:pk>/', ExamDetailView.as_view(), name='exam-detail'),
    path('exams/<int:pk>/status/', ExamStatusView.as_view(), name='exam-status'),
    path('exams/<int:pk>/retry/', ExamRetryView.as_view(), name='exam-retry'),
    path('stats/', QuizStatsView.as_view(), name='quiz-stats'),
    path('favorite/toggle/', ToggleFavoriteView.as_view(), name='favorite-toggle'),
    path('mastered/toggle/', ToggleMasteredView.as_view(), name='mastered-toggle'),
    path('wrong-questions/insights/', WrongQuestionInsightsView.as_view(), name='wrong-questions-insights'),
    path('knowledge-points/subjects/', KnowledgePointSubjectsView.as_view(), name='knowledge-point-subjects'),
    path('knowledge-points/', KnowledgePointListView.as_view(), name='knowledge-point-list'),
    path('knowledge-points/<int:pk>/', KnowledgePointDetailView.as_view(), name='knowledge-point-detail'),
    path('knowledge-points/import-md/', KnowledgePointImportMDView.as_view(), name='knowledge-point-import-md'),
    path('knowledge-points/export-md/', KnowledgePointExportMDView.as_view(), name='knowledge-point-export-md'),
    # 知识图边（教师端）
    path('knowledge-edges/', KnowledgeEdgeListCreateView.as_view(), name='knowledge-edge-list'),
    path('knowledge-edges/bulk/', KnowledgeEdgeBulkCreateView.as_view(), name='knowledge-edge-bulk'),
    path('knowledge-edges/<int:pk>/', KnowledgeEdgeDetailView.as_view(), name='knowledge-edge-detail'),
    path('admin/questions/', AdminQuestionListView.as_view(), name='admin-question-list'),
    # 教研任务中心
    path('admin/pipeline-tasks/', AdminContentPipelineTaskListView.as_view(), name='admin-pipeline-task-list'),
    path('admin/pipeline-metrics/', AdminContentPipelineMetricsView.as_view(), name='admin-pipeline-metrics'),
    path('admin/pipeline-tasks/<int:pk>/', AdminContentPipelineTaskDetailView.as_view(), name='admin-pipeline-task-detail'),
    path('admin/prompt-templates/', AdminPromptTemplateListView.as_view(), name='admin-prompt-template-list'),
    path('admin/prompt-templates/detail/', AdminPromptTemplateDetailView.as_view(), name='admin-prompt-template-detail'),
]

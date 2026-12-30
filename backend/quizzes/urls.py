from django.urls import path
from .views_question import (
    QuestionListView, QuestionDetailView,
    AdminQuestionListView,
)
from .views_exam import (
    SubmitExamView, ExamDetailView, ExamStatusView, ExamListView, ExamRetryView, ExamSubmissionView, ExamAnswerFileView,
)
from .views_memorix import (
    ToggleFavoriteView, ToggleMasteredView, QuizStatsView,
    WrongQuestionInsightsView,
)
from .views_knowledge import (
    KnowledgePointListView, KnowledgePointDetailView,
)
urlpatterns = [
    path('questions/', QuestionListView.as_view(), name='question-list'),
    path('questions/<int:pk>/', QuestionDetailView.as_view(), name='question-detail'),
    path('submit-exam/', SubmitExamView.as_view(), name='quiz-submit-exam'),
    path('submissions/<uuid:submission_id>/', ExamSubmissionView.as_view(), name='exam-submission'),
    path('exams/', ExamListView.as_view(), name='exam-list'),
    path('exams/<int:pk>/', ExamDetailView.as_view(), name='exam-detail'),
    path('exams/<int:pk>/answer-files/<int:index>/', ExamAnswerFileView.as_view(), name='exam-answer-file'),
    path('exams/<int:pk>/status/', ExamStatusView.as_view(), name='exam-status'),
    path('exams/<int:pk>/retry/', ExamRetryView.as_view(), name='exam-retry'),
    path('stats/', QuizStatsView.as_view(), name='quiz-stats'),
    path('favorite/toggle/', ToggleFavoriteView.as_view(), name='favorite-toggle'),
    path('mastered/toggle/', ToggleMasteredView.as_view(), name='mastered-toggle'),
    path('wrong-questions/insights/', WrongQuestionInsightsView.as_view(), name='wrong-questions-insights'),
    path('knowledge-points/', KnowledgePointListView.as_view(), name='knowledge-point-list'),
    path('knowledge-points/<int:pk>/', KnowledgePointDetailView.as_view(), name='knowledge-point-detail'),
    path('admin/questions/', AdminQuestionListView.as_view(), name='admin-question-list'),
]

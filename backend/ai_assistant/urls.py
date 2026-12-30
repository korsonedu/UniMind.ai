from django.urls import path
from .views import (
    AIChatView, AIChatListView, AIChatMessageDeleteView, AIChatDeleteConversationView, AIChatStreamView,
    AgentMemoryListCreateView, AgentMemoryDetailView,
    BotListView,
    ConversationListView,
    ExternalAudioSnippetView,
    SemanticMemoryListView, SemanticMemoryDeleteView,
    ActionCardInteractionView,
)
from .views_chat_materials import ChatDocumentView, ChatReferenceView
from .views_share import MessageLinkView, shared_message
from .views_recovery import ChatRequestStatusView
from .views_dashboard import XiaoYuDashboardView
from .views_projects import (
    ConversationDetailView, ProjectBlockConversationView, ProjectListCreateView, ProjectDetailView,
    ProjectSectionViewSet,
)
from .views_dsh import DshContextView, DshToolView, DshChatView, DshSessionView, DshStatusView, DshChatStreamView, DshSessionListView, DshConfirmView, DshSubmissionView
from .views_api import (
    practice_start_view, practice_pre_grade_view, practice_submit_view, practice_session_view,
    feedback_view,
)
from .views_learning_experiments import LearningExperimentView

from .views_learning import LearningExposurePresentView, ProjectLearningView, ProjectLearningKnowledgeView
from .views_learning_tasks import ProjectLearningTaskListView, ProjectLearningTaskDetailView
from .views_ulp import UnitView, ReviewView, TeachingView
from .views_workbench import (
    ProjectNoteListView, ProjectSourceBatchSelectView, ProjectSourceDetailView, ProjectSourceFileView,
    ProjectSourceImportView, ProjectSourceListView, ProjectSourceUploadView, ProjectStudioDetailView,
    ProjectStudioListView, ProjectStudioSaveNoteView, ProjectStudioSubmitQuizView, ProjectWorkbenchOverviewView,
)
from .views_project_files import ProjectFileOperationView, ProjectLocalFolderView

from .views_workbench_qbank import (
    ProjectQuestionBankDetailView, ProjectQuestionBankExamView, ProjectQuestionBankExportView,
    ProjectQuestionBankListView, ProjectQuestionItemAnswerView, ProjectQuestionItemFigureView,
    ProjectQuestionItemView,
)

from .views_learning_memory import LearningMemoryGrantsView, LearningMemoryGrantView, LearningMemoryMcpView
from .views_learning_memory_sources import LearningMemorySourcesView, LearningMemorySourceView
from .views_mcp_client import ExternalMcpServerDetailView, ExternalMcpServerListCreateView, ExternalMcpServerSyncView

urlpatterns = [
    path('projects/<int:pk>/learning/ulp/', UnitView.as_view(), name='project-ulp'),
    path('projects/<int:pk>/learning/ulp/teach/<uuid:build_id>/', TeachingView.as_view(), name='project-ulp-teach'),
    path('ulp/reviews/', ReviewView.as_view(), name='ulp-reviews'),
    path('learning/exposure/present/', LearningExposurePresentView.as_view(), name='learning-exposure-present'),
    path('learning-memory/mcp/', LearningMemoryMcpView.as_view(), name='learning-memory-mcp'),
    path('learning-memory/grants/', LearningMemoryGrantsView.as_view(), name='workspace-learning-memory-grants'),
    path('learning-memory/grants/<int:grant_id>/', LearningMemoryGrantView.as_view(), name='workspace-learning-memory-grant'),
    path('mcp-servers/', ExternalMcpServerListCreateView.as_view(), name='external-mcp-server-list'),
    path('mcp-servers/<int:server_id>/', ExternalMcpServerDetailView.as_view(), name='external-mcp-server-detail'),
    path('mcp-servers/<int:server_id>/sync/', ExternalMcpServerSyncView.as_view(), name='external-mcp-server-sync'),
    path('projects/<int:project_id>/learning-memory/sources/', LearningMemorySourcesView.as_view(), name='learning-memory-sources'),
    path('projects/<int:project_id>/learning-memory/sources/<int:source_link_id>/', LearningMemorySourceView.as_view(), name='learning-memory-source'),
    path('projects/<int:project_id>/learning-memory/grants/', LearningMemoryGrantsView.as_view(), name='learning-memory-grants'),
    path('projects/<int:project_id>/learning-memory/grants/<int:grant_id>/', LearningMemoryGrantView.as_view(), name='learning-memory-grant'),
    path('projects/<int:pk>/learning/tasks/', ProjectLearningTaskListView.as_view(), name='project-learning-tasks'),
    path('projects/<int:pk>/learning/tasks/<uuid:task_id>/', ProjectLearningTaskDetailView.as_view(), name='project-learning-task'),
    path('projects/<int:pk>/learning/knowledge/', ProjectLearningKnowledgeView.as_view(), name='project-learning-knowledge'),
    path('projects/<int:pk>/learning/', ProjectLearningView.as_view(), name='project-learning'),
    path('learning-experiments/<uuid:conversation_id>/<uuid:experiment_id>/', LearningExperimentView.as_view(), name='learning-experiment'),
    path('learning-actions/confirm/', DshConfirmView.as_view(), name='learning-action-confirm'),
    path('learning-actions/<uuid:request_id>/', DshSubmissionView.as_view(), name='learning-action-submission'),
    path('dsh/context/', DshContextView.as_view(), name='dsh-context'),
    path('dsh/tools/<str:name>/', DshToolView.as_view(), name='dsh-tool'),
    path('dsh/status/', DshStatusView.as_view(), name='dsh-status'),
    path('dsh/chat/stream/', DshChatStreamView.as_view(), name='dsh-chat-stream'),
    path('dsh/chat/', DshChatView.as_view(), name='dsh-chat'),
    path('dsh/sessions/', DshSessionListView.as_view(), name='dsh-sessions'),
    path('dsh/session/<str:action>/', DshSessionView.as_view(), name='dsh-session'),
    path('dashboard/', XiaoYuDashboardView.as_view(), name='xiaoyu-dashboard'),
    path('chat/document/', ChatDocumentView.as_view()),
    path('chat/references/', ChatReferenceView.as_view()),
    path('chat/', AIChatView.as_view(), name='ai-chat'),
    path('chat/stream/', AIChatStreamView.as_view(), name='ai-chat-stream'),
    path('external-audio-snippet/', ExternalAudioSnippetView.as_view(), name='external-audio-snippet'),
    path('chat-requests/<uuid:request_id>/', ChatRequestStatusView.as_view(), name='ai-chat-request-status'),
    path('history/', AIChatListView.as_view(), name='ai-chat-history'),
    path('conversations/', ConversationListView.as_view(), name='conversation-list'),
    path('conversations/<uuid:conversation_id>/', ConversationDetailView.as_view(), name='conversation-detail'),
    path('project-sections/', ProjectSectionViewSet.as_view({'get': 'list', 'post': 'create'}),
         name='project-section-list'),
    path('project-sections/<int:pk>/', ProjectSectionViewSet.as_view({'patch': 'partial_update', 'delete': 'destroy'}),
         name='project-section-detail'),
    path('projects/', ProjectListCreateView.as_view(), name='conversation-project-list'),
    path('projects/<int:pk>/', ProjectDetailView.as_view(), name='conversation-project-detail'),
    path('projects/<int:pk>/block-conversations/', ProjectBlockConversationView.as_view(), name='project-block-conversation'),
    path('projects/<int:pk>/workbench-overview/', ProjectWorkbenchOverviewView.as_view(), name='project-workbench-overview'),
    path('projects/<int:pk>/studio/', ProjectStudioListView.as_view(), name='project-studio-list'),
    path('projects/<int:pk>/studio/<uuid:artifact_id>/', ProjectStudioDetailView.as_view(), name='project-studio-detail'),
    path('projects/<int:pk>/studio/<uuid:artifact_id>/save-note/', ProjectStudioSaveNoteView.as_view(), name='project-studio-save-note'),
    path('projects/<int:pk>/studio/<uuid:artifact_id>/submit-quiz/', ProjectStudioSubmitQuizView.as_view(), name='project-studio-submit-quiz'),
    path('projects/<int:pk>/question-banks/', ProjectQuestionBankListView.as_view(), name='project-question-bank-list'),
    path('projects/<int:pk>/question-banks/<uuid:bank_id>/', ProjectQuestionBankDetailView.as_view(), name='project-question-bank-detail'),
    path('projects/<int:pk>/question-banks/<uuid:bank_id>/items/<uuid:item_id>/', ProjectQuestionItemView.as_view(), name='project-question-item-detail'),
    path('projects/<int:pk>/question-banks/<uuid:bank_id>/items/<uuid:item_id>/answer/', ProjectQuestionItemAnswerView.as_view(), name='project-question-item-answer'),
    path('projects/<int:pk>/question-banks/<uuid:bank_id>/items/<uuid:item_id>/figure/', ProjectQuestionItemFigureView.as_view(), name='project-question-item-figure'),
    path('projects/<int:pk>/question-banks/<uuid:bank_id>/exam-submit/', ProjectQuestionBankExamView.as_view(), name='project-question-bank-exam-submit'),
    path('projects/<int:pk>/question-banks/<uuid:bank_id>/export/', ProjectQuestionBankExportView.as_view(), name='project-question-bank-export'),
    path('projects/<int:pk>/notes/', ProjectNoteListView.as_view(), name='project-note-list'),
    path('projects/<int:pk>/local-folder/', ProjectLocalFolderView.as_view(), name='project-local-folder'),
    path('projects/<int:pk>/local-folder/operations/<uuid:operation_id>/', ProjectFileOperationView.as_view(), name='project-file-operation'),
    path('projects/<int:pk>/sources/', ProjectSourceListView.as_view(), name='project-source-list'),
    path('projects/<int:pk>/sources/upload/', ProjectSourceUploadView.as_view(), name='project-source-upload'),
    path('projects/<int:pk>/sources/import/', ProjectSourceImportView.as_view(), name='project-source-import'),
    path('projects/<int:pk>/sources/batch-select/', ProjectSourceBatchSelectView.as_view(), name='project-source-batch-select'),
    path('projects/<int:pk>/sources/<uuid:source_id>/', ProjectSourceDetailView.as_view(), name='project-source-detail'),
    path('projects/<int:pk>/sources/<uuid:source_id>/file/', ProjectSourceFileView.as_view(), name='project-source-file'),
    path('messages/delete/', AIChatMessageDeleteView.as_view(), name='ai-chat-messages-delete'),
    path('messages/<int:pk>/share/', MessageLinkView.as_view(), name='ai-message-link'),
    path('shared/<uuid:token>/', shared_message, name='ai-shared-message'),
    path('messages/<int:pk>/', AIChatMessageDeleteView.as_view(), name='ai-chat-message-delete'),
    path('delete-conversation/', AIChatDeleteConversationView.as_view(), name='ai-chat-delete-conversation'),
    path('memories/', AgentMemoryListCreateView.as_view(), name='agent-memory-list'),
    path('memories/<int:pk>/', AgentMemoryDetailView.as_view(), name='agent-memory-detail'),
    path('memories/semantics/', SemanticMemoryListView.as_view(), name='semantic-memory-list'),
    path('memories/semantics/clear/', SemanticMemoryDeleteView.as_view(), name='semantic-memory-clear'),
    path('memories/semantics/<str:memory_id>/', SemanticMemoryDeleteView.as_view(), name='semantic-memory-detail'),
    path('bots/', BotListView.as_view(), name='bot-list'),
    path('card-interactions/', ActionCardInteractionView.as_view(), name='card-interactions'),

    # Practice session
    path('practice/session/<str:session_id>/', practice_session_view, name='practice-session'),
    path('practice/start/', practice_start_view, name='practice-start'),
    path('practice/pre-grade/', practice_pre_grade_view, name='practice-pre-grade'),
    path('practice/submit/', practice_submit_view, name='practice-submit'),

    # Feedback
    path('feedback/', feedback_view, name='ai-feedback'),
]

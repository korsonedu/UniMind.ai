from django.urls import path

from .views import (
    BlockResourceView,
    BuildAdjustView,
    BuildCreateView,
    BuildDetailView,
    BuildCancelView,
    BuildGraftView,
    BuildIntakeView,
    BuildResumeView,
    BuildRetentionView,
    BuildStatusView,
    PrioritizeBlockView,
    SourceAlignmentDetailView,
    TreePublicAssetView,
    TreeSourceAlignView,
    TreeSourceDetailView,
    TreeSourceListView,
)

app_name = 'knowledge_builder'
urlpatterns = [
    path('', BuildCreateView.as_view(), name='create'),
    path('intake/', BuildIntakeView.as_view(), name='knowledge-builder-intake'),
    path('<uuid:build_id>/status/', BuildStatusView.as_view(), name='status'),
    path('<uuid:build_id>/resume/', BuildResumeView.as_view(), name='resume'),
    path('<uuid:build_id>/cancel/', BuildCancelView.as_view(), name='cancel'),
    path('<uuid:build_id>/graft/', BuildGraftView.as_view(), name='graft'),
    path('<uuid:build_id>/adjust/', BuildAdjustView.as_view(), name='adjust'),
    path('<uuid:build_id>/retention/', BuildRetentionView.as_view(), name='retention'),
    path('<uuid:build_id>/', BuildDetailView.as_view(), name='detail'),
    path('<uuid:build_id>/public-assets/', TreePublicAssetView.as_view(), name='knowledge-builder-public-assets'),
    path('<uuid:build_id>/sources/', TreeSourceListView.as_view(), name='knowledge-builder-sources'),
    path('<uuid:build_id>/sources/<uuid:source_id>/', TreeSourceDetailView.as_view(), name='knowledge-builder-source-detail'),
    path('<uuid:build_id>/sources/<uuid:source_id>/align/', TreeSourceAlignView.as_view(), name='knowledge-builder-source-align'),
    path('<uuid:build_id>/sources/<uuid:source_id>/alignments/<int:alignment_id>/', SourceAlignmentDetailView.as_view(), name='knowledge-builder-source-alignment-detail'),
    path('<uuid:build_id>/blocks/<int:block_id>/resources/', BlockResourceView.as_view(), name='knowledge-builder-block-resources'),
    path('<uuid:build_id>/blocks/<int:block_id>/prioritize/', PrioritizeBlockView.as_view(), name='prioritize'),
]

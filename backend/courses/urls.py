from django.urls import path
from .views import (
    CourseListView, CourseDetailView,
    AlbumListView, AlbumDetailView, AlbumCoursesView,
    VideoProgressUpdateView,
    CourseOutlineView, CourseTranscriptView,
)
from .views_tags import TagListView
from .portal import LearningProgressView, LearningActivityView, WatchLaterListView, WatchLaterDetailView
from .modules import ModuleListView, ModuleDetailView
from .offline import OfflineManifestView, OfflineAccessView, OfflineProgressView

urlpatterns = [
    path('offline-access/', OfflineAccessView.as_view(), name='course-offline-access'),
    path('<int:pk>/offline-manifest/', OfflineManifestView.as_view(), name='course-offline-manifest'),
    path('<int:pk>/offline-progress/', OfflineProgressView.as_view(), name='course-offline-progress'),
    path('modules/', ModuleListView.as_view(), name='course-module-list'),
    path('modules/<int:pk>/', ModuleDetailView.as_view(), name='course-module-detail'),
    path('learning-progress/', LearningProgressView.as_view(), name='course-learning-progress'),
    path('learning-activity/', LearningActivityView.as_view(), name='course-learning-activity'),
    path('watch-later/', WatchLaterListView.as_view(), name='course-watch-later'),
    path('<int:pk>/watch-later/', WatchLaterDetailView.as_view(), name='course-watch-later-detail'),
    path('', CourseListView.as_view(), name='course-list'),
    path('tags/', TagListView.as_view(), name='tag-list'),
    path('<int:pk>/', CourseDetailView.as_view(), name='course-detail'),
    path('<int:pk>/outline/', CourseOutlineView.as_view(), name='course-outline'),
    path('<int:pk>/transcript/', CourseTranscriptView.as_view(), name='course-transcript'),
    path('albums/', AlbumListView.as_view(), name='album-list'),
    path('albums/<int:pk>/', AlbumDetailView.as_view(), name='album-detail'),
    path('albums/<int:album_id>/courses/', AlbumCoursesView.as_view(), name='album-courses'),
    path('<int:pk>/progress/', VideoProgressUpdateView.as_view(), name='video-progress-update'),
]

from django.urls import path
from .desktop import DesktopPreviewReleaseView, DesktopReleaseView
from .views import (
    LegalDocumentView, LegalDocumentListView, CsrfTokenView,
    MediaTicketView,
)

urlpatterns = [
    path('csrf/', CsrfTokenView.as_view(), name='csrf-token'),
    path('media-ticket/', MediaTicketView.as_view(), name='media-ticket'),
    path('desktop-release/', DesktopReleaseView.as_view(), name='desktop-release'),
    path('desktop-preview-release/', DesktopPreviewReleaseView.as_view(), name='desktop-preview-release'),
    path('legal/', LegalDocumentListView.as_view(), name='legal-list'),
    path('legal/<str:doc_type>/', LegalDocumentView.as_view(), name='legal-detail'),
]

from django.urls import path, include
from .views_activity import LearningSessionView
from .views_learning import RetiredLearningCatalogView, MyLearningAccessView
from .views import (
    RegisterView, LoginView, LoginByCodeView, NativeSessionView, UserDetailView, UpdateProfileView,
    TourDismissView,
    UpdateEmailView, UpdatePasswordView,
    SendVerificationCodeView, LogoutView,
    DiagnosticGenerateView, DiagnosticSubmitView, DiagnosticReassessView,
    AnalyticsDashboardView, AnalyticsExportView,
    AccountDeleteView, DataExportView,
    AvatarProxyView,
    UserCheckInView,
    PushSubscribeView,
)
from .views_institution import RetiredInstitutionView, InstitutionFeatureView
from .accounts import desktop

urlpatterns = [
    path('workspace/', include('users.workspaces.urls')),
    path('learning/catalog/', RetiredLearningCatalogView.as_view(), name='learning-catalog'),
    path('learning/access/', MyLearningAccessView.as_view(), name='learning-access'),
    # Auth & profile
    path('desktop-auth/confirm/', desktop.confirm, name='desktop-auth-confirm'),
    path('desktop-auth/start/', desktop.start, name='desktop-auth-start'),
    path('desktop-auth/exchange/', desktop.exchange, name='desktop-auth-exchange'),
    path('desktop-auth/session/', desktop.device_session, name='desktop-auth-session'),
    path('register/', RegisterView.as_view(), name='register'),
    path('login/', LoginView.as_view(), name='login'),
    path('login-by-code/', LoginByCodeView.as_view(), name='login-by-code'),
    path('native-session/', NativeSessionView.as_view(), name='native-session'),
    path('logout/', LogoutView.as_view(), name='logout'),
    path('send-verification-code/', SendVerificationCodeView.as_view(), name='send-verification-code'),
    path('me/', UserDetailView.as_view(), name='user-detail'),
    path('me/learning-sessions/', LearningSessionView.as_view(), name='learning-session'),
    path('me/update/', UpdateProfileView.as_view(), name='user-update'),
    path('me/tour-dismiss/', TourDismissView.as_view(), name='tour-dismiss'),
    path('me/email/', UpdateEmailView.as_view(), name='email-update'),
    path('me/password/', UpdatePasswordView.as_view(), name='password-update'),
    path('me/activate/', RetiredInstitutionView.as_view(), name='activate-membership'),

    path('me/diagnostic/generate/', DiagnosticGenerateView.as_view(), name='diagnostic-generate'),
    path('me/diagnostic/submit/', DiagnosticSubmitView.as_view(), name='diagnostic-submit'),
    path('me/diagnostic/reassess/', DiagnosticReassessView.as_view(), name='diagnostic-reassess'),

    # System

    # Admin
    path('admin/analytics/dashboard/', AnalyticsDashboardView.as_view(), name='admin-analytics-dashboard'),
    path('admin/analytics/export/', AnalyticsExportView.as_view(), name='admin-analytics-export'),

    # Retired institution operations
    path('institutions/<int:pk>/activate/', RetiredInstitutionView.as_view(), name='institution-activate'),
    path('institutions/<int:pk>/deactivate/', RetiredInstitutionView.as_view(), name='institution-deactivate'),
    path('institutions/<int:pk>/change-plan/', RetiredInstitutionView.as_view(), name='institution-change-plan'),
    path('institutions/<int:pk>/preview/', RetiredInstitutionView.as_view(), name='institution-preview'),

    # Institution — self-service (current user's institution)
    path('institution/me/', RetiredInstitutionView.as_view(), name='institution-me'),
    path('institution/me/update/', RetiredInstitutionView.as_view(), name='institution-self-update'),
    path('institution/me/directions/', RetiredInstitutionView.as_view(), name='institution-directions-update'),
    path('institution/me/features/', InstitutionFeatureView.as_view(), name='institution-features'),
    path('institution/me/regenerate-invite-slug/', RetiredInstitutionView.as_view(), name='regenerate-invite-slug'),
    path('institution/me/bulk-init/', RetiredInstitutionView.as_view(), name='institution-bulk-init'),
    path('institution/join-by-invite-slug/', RetiredInstitutionView.as_view(), name='institution-join-by-invite-slug'),
    path('check-invite/', RetiredInstitutionView.as_view(), name='check-invite'),

    # Institution — students
    path('institution/me/students/', RetiredInstitutionView.as_view(), name='institution-student-list'),
    path('institution/me/students/ranking/', RetiredInstitutionView.as_view(), name='institution-student-ranking'),
    path('institution/me/students/<int:pk>/', RetiredInstitutionView.as_view(), name='institution-student-detail'),
    path('institution/me/students/<int:pk>/stats/', RetiredInstitutionView.as_view(), name='institution-student-stats'),
    path('institution/me/students/<int:pk>/reset-password/', RetiredInstitutionView.as_view(), name='institution-student-reset-password'),

    # Institution — members (owner + teacher management)
    path('institution/me/members/', RetiredInstitutionView.as_view(), name='institution-member-list'),
    path('institution/me/members/<int:pk>/role/', RetiredInstitutionView.as_view(), name='institution-member-role'),


    # Institution — audit log
    path('institution/me/audit-logs/', RetiredInstitutionView.as_view(), name='institution-audit-logs'),

    # Institution — notification config
    path('institution/me/notification-config/', RetiredInstitutionView.as_view(), name='institution-notification-config'),
    path('institution/me/data-export/', RetiredInstitutionView.as_view(), name='institution-data-export'),


    # Institution — student health (churn risk)
    path('institution/me/student-health/', RetiredInstitutionView.as_view(), name='institution-student-health'),

    # Institution invites + join requests
    path('institution/me/invites/', RetiredInstitutionView.as_view(), name='institution-invite-list'),
    path('institution/me/invites/<int:pk>/', RetiredInstitutionView.as_view(), name='institution-invite-detail'),
    path('institution/me/join-requests/', RetiredInstitutionView.as_view(), name='institution-join-request-list'),
    path('institution/me/join-requests/<int:pk>/review/', RetiredInstitutionView.as_view(), name='institution-join-request-review'),


    # Retired plan invite code writes
    path('admin/plan-invite-codes/generate/', RetiredInstitutionView.as_view(), name='plan-invite-codes-generate'),
    path('admin/plan-invite-codes/<int:pk>/deactivate/', RetiredInstitutionView.as_view(), name='plan-invite-codes-deactivate'),


    # Account management (P0: 个保法合规)
    path('me/delete/', AccountDeleteView.as_view(), name='account-delete'),
    path('me/data-export/', DataExportView.as_view(), name='data-export'),

    # Avatar proxy
    path('avatar/<str:style>/<str:seed>/', AvatarProxyView.as_view(), name='avatar-proxy'),

    # Check-in
    path('me/checkin/', UserCheckInView.as_view(), name='user-checkin'),


    # API platform
    path('institution/me/api-keys/', RetiredInstitutionView.as_view(), name='api-key-list'),
    path('institution/me/api-keys/<int:pk>/', RetiredInstitutionView.as_view(), name='api-key-detail'),

    # Push notifications
    path('me/push-subscribe/', PushSubscribeView.as_view(), name='push-subscribe'),
]

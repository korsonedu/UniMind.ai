from django.db.models import Q
from rest_framework import generics, permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from users.workspaces.identity import learner_identity
from .models import Notification, RETIRED_NOTIFICATION_TYPES
from .serializers import NotificationSerializer


def _visible_notifications(user):
    scope = Q(recipient=user)
    identity = learner_identity(user)
    if identity:
        scope |= Q(recipient_id=identity.account_id, is_broadcast=True)
    return Notification.objects.filter(scope).exclude(ntype__in=RETIRED_NOTIFICATION_TYPES)


class NotificationListView(generics.ListAPIView):
    serializer_class = NotificationSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return _visible_notifications(self.request.user)


class MarkAsReadView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk=None):
        notifications = _visible_notifications(request.user)
        if pk:
            notifications = notifications.filter(pk=pk)
        notifications.update(is_read=True)
        return Response({'status': 'ok'})


class UnreadCountView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        count = _visible_notifications(request.user).filter(is_read=False).count()
        return Response({'unread_count': count})


class NotificationClearView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def delete(self, request):
        _visible_notifications(request.user).delete()
        return Response({'status': 'ok'})

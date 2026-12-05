"""Core views: Legal document API. """

from pathlib import Path

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticated
from users.permissions import IsPlatformAdmin
from core.authentication import CookieTokenAuthentication
from core.models import LegalDocument
from django.middleware.csrf import get_token


class CsrfTokenView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({'csrf_token': get_token(request)}, headers={'Cache-Control': 'no-store'})


class MediaTicketView(APIView):
    """POST /api/media-ticket/ — 签发短时媒体访问令牌（300 秒有效，绑定用户与媒体路径）。"""
    authentication_classes = [CookieTokenAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from urllib.parse import quote
        from school_system.media_serve import MEDIA_TICKET_TTL, issue_media_ticket

        raw_path = request.data.get('path') if isinstance(request.data, dict) else None
        issued = issue_media_ticket(request.user, raw_path)
        if issued is None:
            return Response({'error': '无效的媒体路径'}, status=400)
        ticket, media_path = issued
        return Response(
            {
                'ticket': ticket,
                'expires_in': MEDIA_TICKET_TTL,
                'path': f'/media/{quote(media_path, safe="/")}',
            },
            headers={'Cache-Control': 'no-store'},
        )


# ──────────────────────────────────────────────
# 内置法律文档（数据库无记录时的 fallback）
# ──────────────────────────────────────────────

_TERMS_HTML = (Path(__file__).parent / 'legal_documents' / 'terms-2.3.html').read_text(encoding='utf-8').strip()

_PRIVACY_HTML = (Path(__file__).parent / 'legal_documents' / 'privacy-2.2.html').read_text(encoding='utf-8').strip()

_LEGAL_FALLBACK = {
    'terms': {
        'doc_type': 'terms',
        'doc_type_display': '用户协议',
        'version': '2.3',
        'title': '用户协议',
        'content': _TERMS_HTML,
        'effective_date': '2026-12-05',
    },
    'privacy': {
        'doc_type': 'privacy',
        'doc_type_display': '隐私政策',
        'version': '2.2',
        'title': '隐私政策',
        'content': _PRIVACY_HTML,
        'effective_date': '2026-12-06',
    },
}


class LegalDocumentView(APIView):
    """获取法律文档（公开接口）。

    GET /api/legal/<doc_type>/?version=1.0
    doc_type: privacy | terms
    不传 version 则返回当前生效版本。指定不可用的版本时返回 404。
    """
    permission_classes = [AllowAny]

    def get(self, request, doc_type):
        from .legal_reference import with_reference_translation
        if doc_type not in dict(LegalDocument.DOC_TYPE_CHOICES):
            return Response({'error': '无效的文档类型'}, status=404)

        version = request.query_params.get('version')
        qs = LegalDocument.objects.filter(doc_type=doc_type, is_active=True)

        if version:
            doc = qs.filter(version=version).first()
        else:
            doc = qs.order_by('-effective_date').first()

        # 数据库无记录时返回内置默认内容
        if not doc:
            fallback = _LEGAL_FALLBACK.get(doc_type)
            if not fallback or (version and (version != fallback['version'] or qs.exists())):
                return Response({'error': '文档不存在'}, status=404)
            return Response(with_reference_translation(fallback))

        return Response(with_reference_translation({
            'doc_type': doc.doc_type,
            'doc_type_display': doc.get_doc_type_display(),
            'version': doc.version,
            'title': doc.title,
            'content': doc.content,
            'effective_date': str(doc.effective_date),
        }))


class LegalDocumentListView(APIView):
    """获取所有生效法律文档列表（公开接口）。

    GET /api/legal/
    """
    permission_classes = [AllowAny]

    def get(self, request):
        docs = LegalDocument.objects.filter(is_active=True).order_by('doc_type', '-effective_date')
        # 每种类型只返回最新版
        seen = {}
        for doc in docs:
            if doc.doc_type not in seen:
                seen[doc.doc_type] = {
                    'doc_type': doc.doc_type,
                    'doc_type_display': doc.get_doc_type_display(),
                    'version': doc.version,
                    'title': doc.title,
                    'effective_date': str(doc.effective_date),
                }
        return Response(list(seen.values()))

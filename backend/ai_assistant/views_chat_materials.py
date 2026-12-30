"""Preview a one-turn document without creating a project or a learning record."""
from pathlib import Path
from zipfile import ZipFile

from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from users.permissions import IsMember
from .services.facts.workbench_parsers import parse_docx_file, parse_pdf_document, parse_pptx_file


class ChatDocumentView(APIView):
    permission_classes = [IsMember]
    parser_classes = [MultiPartParser]

    def post(self, request):
        file = request.FILES.get('file')
        if not file or file.size > 10 * 1024 * 1024:
            raise ValidationError('请上传不超过 10 MB 的资料。')
        suffix = Path(file.name).suffix.lower()
        try:
            if suffix in ('.txt', '.md'):
                text = file.read().decode('utf-8-sig')
            else:
                if suffix == '.pdf':
                    chunks, _ = parse_pdf_document(file, preserve_page_anchors=True)
                elif suffix in ('.docx', '.pptx'):
                    with ZipFile(file) as archive:
                        if sum(item.file_size for item in archive.infolist()) > 50 * 1024 * 1024:
                            raise ValidationError('文档解压后过大。')
                    file.seek(0)
                    chunks = (parse_docx_file if suffix == '.docx' else parse_pptx_file)(file)
                else:
                    raise ValidationError('请选择 PDF、Word、PPT、TXT 或 Markdown。')
                text = '\n\n'.join(f"{row['locator_label']} {row['content']}" for row in chunks
                                   if not row.get('metadata', {}).get('needs_vision'))
        except ValidationError:
            raise
        except Exception as exc:
            raise ValidationError('无法读取文档，请检查文件内容和编码。') from exc
        text = text.replace('\x00', '').strip()
        if not text:
            raise ValidationError('未提取到文字，可以上传页面截图。')
        return Response({'title': file.name[:240], 'text': text[:12000], 'truncated': len(text) > 12000})


class ChatReferenceView(APIView):
    permission_classes = [IsMember]

    def get(self, request):
        from .services.runtime.chat_materials import Reference, lookup, resolve
        from .services.runtime.ulr_history import require_origin
        if 'id' in request.query_params:
            item = Reference(data=request.query_params)
            item.is_valid(raise_exception=True)
            return Response(resolve(request.user, None, {'references': [item.validated_data]}, require_origin=require_origin)['references'][0])
        return Response(list(lookup(request.user, request.query_params.get('kind'), request.query_params.get('q', '')[:120], require_origin=require_origin)))

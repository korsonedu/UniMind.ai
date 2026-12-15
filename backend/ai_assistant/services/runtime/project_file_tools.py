import base64
import io
import json
import time
from uuid import UUID, uuid4

from django.core.cache import cache
from docx import Document

from ai_assistant.models import ConversationProject


PROJECT_FILE_TOOL = {
    'type': 'function',
    'function': {
        'name': 'project_file',
        'description': (
            '在当前项目关联的桌面目录中查看、搜索、读取、新建或编辑本地文件。'
            '使用目录相对路径。create 支持 .md、.txt 和 .docx，read 和 edit 支持 .md 和 .txt。'
            'PDF、Word 等已解析的项目资料请使用 search_workbench_sources 或 read_workbench_source_chunks 读取正文。'
            '编辑需要先读取并取得 revision，再用 old_text 和 new_text 替换一处原文。'
            '创建 Word 时提供 document_blocks，写入结果以工具回执为准。'
        ),
        'parameters': {
            'type': 'object', 'additionalProperties': False, 'required': ['action'],
            'properties': {
                'action': {'type': 'string', 'enum': ['list', 'search', 'read', 'create', 'edit']},
                'path': {'type': 'string', 'maxLength': 2048, 'description': '文件或目录的相对路径。list 可省略以查看根目录。'},
                'query': {'type': 'string', 'maxLength': 160, 'description': 'search 时查找文件名。'},
                'offset': {'type': 'integer', 'minimum': 0, 'description': 'read 续读时使用上次返回的 next_offset。'},
                'content': {'type': 'string', 'maxLength': 120000},
                'revision': {'type': 'string', 'maxLength': 64},
                'old_text': {'type': 'string', 'minLength': 1, 'maxLength': 40000},
                'new_text': {'type': 'string', 'maxLength': 40000},
                'document_blocks': {
                    'type': 'array', 'minItems': 1, 'maxItems': 300,
                    'items': {
                        'type': 'object', 'additionalProperties': False, 'required': ['kind'],
                        'properties': {
                            'kind': {'type': 'string', 'enum': ['heading', 'paragraph', 'bullet', 'numbered', 'table']},
                            'level': {'type': 'integer', 'minimum': 1, 'maximum': 6},
                            'text': {'type': 'string', 'maxLength': 12000},
                            'rows': {
                                'type': 'array', 'minItems': 1, 'maxItems': 100,
                                'items': {'type': 'array', 'minItems': 1, 'maxItems': 12,
                                          'items': {'type': 'string', 'maxLength': 2000}},
                            },
                        },
                    },
                },
            },
        },
    },
}


def file_request_key(operation_id):
    return f'project-file-operation:{operation_id}'


def valid_folder_id(user, project_id, value):
    if not project_id or not isinstance(value, str):
        return None
    try:
        folder_id = UUID(value)
    except ValueError:
        return None
    if ConversationProject.objects.filter(pk=project_id, user=user, local_folder_id=folder_id).exists():
        return str(folder_id)
    return None


def _word_document(blocks):
    if not blocks:
        raise ValueError('保存 Word 文档需要提供文档内容。')
    document = Document()
    for block in blocks:
        kind = block['kind']
        value = block.get('text', '')
        if kind == 'heading':
            document.add_heading(value, level=block.get('level', 1))
        elif kind == 'table':
            rows = block.get('rows')
            if not rows or any(len(row) != len(rows[0]) for row in rows):
                raise ValueError('表格需要包含列数相同的各行。')
            table = document.add_table(rows=0, cols=len(rows[0]), style='Table Grid')
            for row in rows:
                for cell, text in zip(table.add_row().cells, row, strict=True):
                    cell.text = text
        else:
            document.add_paragraph(value, style={'bullet': 'List Bullet', 'numbered': 'List Number'}.get(kind))
    output = io.BytesIO()
    document.save(output)
    return base64.b64encode(output.getvalue()).decode('ascii')


def execute_project_file(user, project_id, folder_id, arguments, emit, check_active, deadline, reservation_id):
    if len(json.dumps(arguments, ensure_ascii=False)) > 130000:
        return {'error': '本次文件操作的内容过长，请分成较小的文件或修改。'}
    command = arguments.copy()
    path = command.get('path', '')
    if command['action'] == 'create' and path.lower().endswith('.docx'):
        try:
            command['docx'] = _word_document(command.pop('document_blocks', None))
        except ValueError as error:
            return {'error': str(error)}
    check_active()
    ttl = min(15, deadline - time.monotonic())
    if ttl < 1:
        return {'error': '本轮文件操作已超时。'}
    operation_id = str(uuid4())
    key = file_request_key(operation_id)
    cache.set(key, {
        'user': user.pk, 'project': project_id, 'folder': folder_id, 'command': command,
        'expires_at': time.time() + ttl, 'reservation': reservation_id,
    }, timeout=ttl)
    emit({'type': 'project_file_request', 'operation_id': operation_id, 'folder_id': folder_id})
    expires = time.monotonic() + ttl
    try:
        while time.monotonic() < expires:
            check_active()
            result = cache.get(f'{key}:result')
            if result is not None:
                return result
            time.sleep(0.1)
        return {'error': '桌面端未在本轮确认文件操作。'}
    finally:
        cache.delete(key)

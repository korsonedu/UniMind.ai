import base64
import io
import json
import time
from hashlib import sha256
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
            '使用目录相对路径。create 支持 .md、.txt 和 .docx，edit 支持 .md 和 .txt。'
            'read 可读文本及已选中且已解析的 PDF、Word 等项目资料，后者用 next_chunk 作为续读 offset。'
            '编辑需要先读取并取得 revision，再用 old_text 和 new_text 替换一处原文。'
            '短 Word 用 create 和 document_blocks。长 Word 用 create_document 指定 .docx 路径建草稿，'
            '用 append_document 按 next_part 依次传 part 和新增 document_blocks，最后用 finalize_document 保存。'
            '草稿操作都使用同一路径，重试时按已完成部分续写。对用户只说明主要阶段和结果，不报告草稿分段序号或数量。只有 saved=true 表示文件已落盘。'
            '创建或续写草稿时用 remaining_work 简记尚未完成的内容，供中断后继续。'
            '创建或定稿时，整项任务已完成用 complete=true，仍有其他文件或工作要处理用 complete=false。'
        ),
        'parameters': {
            'type': 'object', 'additionalProperties': False, 'required': ['action'],
            'properties': {
                'action': {'type': 'string', 'enum': ['list', 'search', 'read', 'create', 'edit',
                    'create_document', 'append_document', 'finalize_document']},
                'path': {'type': 'string', 'maxLength': 2048, 'description': '文件或目录的相对路径。list 可省略以查看根目录。'},
                'query': {'type': 'string', 'maxLength': 160, 'description': 'search 时查找文件名。'},
                'offset': {'type': 'integer', 'minimum': 0, 'description': 'read 续读时使用上次返回的 next_offset。'},
                'content': {'type': 'string', 'maxLength': 120000},
                'part': {'type': 'integer', 'minimum': 1},
                'covered_items': {'type': 'array', 'maxItems': 20, 'items': {'type': 'string', 'maxLength': 80},
                                  'description': '本段已写入的核查项名称，与检索 item 对应，包括按要求明确标注缺失的项。'},
                'remaining_work': {'type': 'string', 'maxLength': 500},
                'complete': {'type': 'boolean'},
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


PROGRESS_TTL = 30 * 60


class DocumentDraft:
    """Only the owning request with the same selected versions may resume this draft."""

    def __init__(self, user, project_id, folder_id, reservation_id, versions):
        scope = [user.pk, project_id, folder_id, reservation_id, versions]
        self.key = 'project-doc:' + sha256(json.dumps(scope, sort_keys=True, default=str).encode()).hexdigest()
        self.data = cache.get(self.key) or {}
        self.saved = cache.get(self.key + ':saved') or []

    def progress(self):
        if not self.data:
            return {}
        blocks = self.data['blocks']
        return {'path': self.data['path'], 'next_part': len(self.data['parts']) + 1,
                'covered_items': self.data.get('covered_items', []),
                'remaining_work': self.data.get('remaining_work', ''),
                'blocks': len(blocks), 'headings': [b.get('text', '')[:120] for b in blocks
                    if b['kind'] == 'heading'][-20:],
                'tail': '\n'.join(b.get('text', '') for b in blocks[-4:])[-600:]}

    def stage(self, arguments):
        path = arguments.get('path', '')
        action = arguments['action']
        if not path.lower().endswith('.docx') or any(p in ('', '.', '..') for p in path.split('/')):
            return {'error': '请指定项目内的 .docx 相对路径。'}
        if self.data and self.data['path'] != path:
            return {'error': '请先完成当前草稿。', **self.progress()}
        blocks = arguments.get('document_blocks', [])
        if any(b['kind'] == 'table' and not valid_table(b.get('rows')) for b in blocks):
            return {'error': '表格需要包含列数相同的各行。'}
        if action == 'create_document':
            if self.data:
                digest = sha256(json.dumps(blocks, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                if blocks and self.data['parts'][:1] != [digest]:
                    return {'error': '同名草稿的起始正文不同，请核对草稿后续写。', **self.progress()}
                return self.progress()
            self.data = {'path': path, 'parts': [], 'blocks': []}
        elif not self.data:
            return {'error': '找不到当前版本的草稿，请先创建草稿。'}
        if action == 'finalize_document':
            if not self.data['blocks'] or 'document_blocks' in arguments:
                return {'error': '请先追加正文，再单独定稿。'}
            return None
        if blocks:
            part = 1 if action == 'create_document' else arguments.get('part')
            digest = sha256(json.dumps(blocks, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            parts = self.data['parts']
            if part and part <= len(parts) and parts[part - 1] == digest:
                return self.progress()
            if part != len(parts) + 1 or digest in parts:
                return {'error': '段落序号不连续或内容重复，请按 next_part 续写。', **self.progress()}
            merged = self.data['blocks'] + blocks
            if len(merged) > 1200 or len(json.dumps(merged, ensure_ascii=False)) > 400000:
                return {'error': '草稿已达上限，请先定稿，余下内容另建文档。'}
            self.data['blocks'] = merged
            parts.append(digest)
            covered = self.data.get('covered_items', []) + arguments.get('covered_items', [])
            self.data['covered_items'] = list(dict.fromkeys(covered))[-48:]
        elif action == 'append_document':
            return {'error': '请提供新增的 document_blocks。'}
        self.data['remaining_work'] = arguments.get('remaining_work', '')
        cache.set(self.key, self.data, timeout=PROGRESS_TTL)
        return self.progress()

    def confirm(self, path, *, finalized):
        if path not in self.saved:
            self.saved.append(path)
            cache.set(self.key + ':saved', self.saved, timeout=PROGRESS_TTL)
        if finalized:
            cache.delete(self.key)
            self.data = {}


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


def valid_table(rows):
    return bool(rows) and all(len(row) == len(rows[0]) for row in rows)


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
            if not valid_table(rows):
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
    command = arguments.copy()
    command.pop('complete', None)
    command.pop('remaining_work', None)
    path = command.get('path', '')
    write_key = digest = None
    if command['action'] in ('create', 'edit'):
        # A delivery has its own short-lived ID. Retries of the same write share a receipt.
        identity = [user.pk, project_id, folder_id, reservation_id, command['action'], path,
                    command.get('revision') if command['action'] == 'edit' else None]
        write_key = 'project-write:' + sha256(json.dumps(identity).encode()).hexdigest()
        digest = sha256(json.dumps(command, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        previous = cache.get(write_key)
        if previous:
            if previous.get('unconfirmed'):
                return previous
            if previous['digest'] != digest:
                return {'error': '当前请求已写入同名文件，本次内容不同，未再次写入。'}
            return {'saved': True, 'path': previous['path'], 'replayed': True}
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
        'expires_at': time.time() + ttl, 'reservation': reservation_id, 'write_key': write_key, 'digest': digest,
    }, timeout=ttl)
    expires = time.monotonic() + ttl
    try:
        emit({'type': 'project_file_request', 'operation_id': operation_id, 'folder_id': folder_id})
        while time.monotonic() < expires:
            check_active()
            result = cache.get(f'{key}:result')
            if result is not None:
                return result
            time.sleep(0.1)
        return {'error': '桌面端未在本轮确认文件操作。', 'unconfirmed': True}
    finally:
        cache.delete(key)

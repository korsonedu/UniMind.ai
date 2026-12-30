import json
import re
from pathlib import Path

from django.conf import settings
from rest_framework.exceptions import ValidationError

from ai_assistant.services.runtime.ulr_structured import run_collector


def revise(content, instruction):
    result = run_collector(json.dumps({'正文': content, '修改要求': instruction}, ensure_ascii=False),
        instruction=(Path(settings.BASE_DIR) / 'prompts/notes/revise.txt').read_text(),
        operation='notes.revise', name='submit_note_edits', temperature=0, max_tokens=4000,
        schema={'type': 'object', 'required': ['edits'], 'additionalProperties': False,
                'properties': {'edits': {'type': 'array', 'maxItems': 30, 'items': {
                    'type': 'object', 'required': ['before', 'after'], 'additionalProperties': False,
                    'properties': {'before': {'type': 'string', 'minLength': 1}, 'after': {'type': 'string'}}}}}})
    parts, start = [], 0
    for edit in result['edits']:
        before = edit['before']
        index = content.find(before, start)
        if index < 0 or content.count(before) != 1:
            raise ValidationError('无法准确定位修改位置，已保留原文。')
        parts.extend([content[start:index], edit['after']])
        start = index + len(before)
    updated = ''.join(parts) + content[start:]
    protected = re.compile(r'^[ \t]*>.*$|\]\([^)]+\)', re.MULTILINE)
    if not updated.strip() or updated == content or protected.findall(content) != protected.findall(updated):
        raise ValidationError('未得到能保留原始摘录和来源的修改，已保留原文。')
    return updated

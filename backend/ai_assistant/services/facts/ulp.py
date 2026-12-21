"""Trial evidence stays separate from course grades and the formal assessment ledger."""
from decimal import Decimal
from uuid import uuid4

from rest_framework.exceptions import ValidationError

from ai_assistant.models import ProjectLearningEvent
from ai_engine.observability import resolve_trace_id


def write_event(project, kind, data, *, request_key=None):
    return ProjectLearningEvent.objects.create(project=project, kind=kind,
        request_key=request_key or str(uuid4()), content={**data, 'trace_id': resolve_trace_id()})


def check_answers(item, answers):
    rows = item['rows']
    if not rows:
        if len(answers) != 1 or not answers[0].strip():
            raise ValidationError('请先引用一句原文。')
        matched = answers[0] in item['context']
        return [{'kind': 'quote', 'label': '原文引用', 'correct': matched,
                 'cue': '' if matched else '请从材料中连续引用原句，自己的解释写在下方。'}]
    if len(rows) != len(answers) or any(not value.strip() for value in answers):
        raise ValidationError('请填完各项变化率。')
    result = []
    for row, value in zip(rows, answers):
        rate = Decimal(row['after'] - row['before']) * 100 / row['before']
        correct = Decimal(value) == rate
        result.append({'label': row['label'], 'correct': correct,
                       'cue': '' if correct else row['cue']})
    return result

"""User-visible cards derived from authorized business results, never model HTML."""
import json
import re

from jsonschema import Draft202012Validator
from rest_framework.exceptions import ValidationError


def data_card(title, items, cta=None, note=''):
    payload = {'title': title, 'items': items, 'note': note}
    if cta:
        payload['cta'] = {'label': cta[0], 'link': cta[1]}
    return {'type': 'data_card', 'payload': payload}


def item(label, value, link=None):
    row = {'label': str(label or ''), 'value': str(value)}
    if link:
        row['action_link'] = link
    return row


def learning_path_card(stages, href):
    return data_card('确认学习路径', [item(stage['title'], stage['outcome']) for stage in stages[:10]],
        ('查看并确认学习路径', href), '确认后开始，原学习安排在确认前保持不变。')


def build_tool_card(name, result):
    if name in {'get_learning_stats', 'get_knowledge_mastery_map', 'get_due_reviews', 'get_recent_practice_result', 'get_practice_questions'}:
        return result.get('visual')
    if name == 'manage_learning_knowledge' and 'builds' in result:
        return data_card('选择学习路径', [item(build['subject'], '查看并选择目标范围', build['href']) for build in result['builds']],
            ('生成知识结构', result['create_href']), '先选择范围，再回到小宇确认学习路径。')
    if name == 'manage_learning_knowledge' and result.get('href'):
        return learning_path_card(result.get('pending_plan', {}).get('plan', {}).get('stages', []), result['href'])
    if name == 'manage_learning_tasks' and result.get('diagnostic_support', {}).get('status') == 'disclosed':
        timing = '作答前' if result.get('status') == 'completed' else '此前'
        link = ('打开学习任务', result['href']) if result.get('href') else None
        return data_card(result['title'], [item('独立完成', '需换题复查')], link,
                         f'{timing}已讲过本题解法中的步骤。')
    if name == 'manage_learning_tasks' and result.get('href'):
        return data_card(result['title'], [item('学习任务', '已准备，等待你实际作答')],
            ('打开学习任务', result['href']))
    if name == 'search_courses':
        return data_card('相关课程', [item(c['title'], '打开课程', c['url'])
            for c in result.get('courses', [])[:10]], ('课程中心', '/courses'),
            '' if result.get('courses') else '没有找到匹配课程。')
    if name == 'search_asr':
        return data_card('课程讲稿来源', [item(f"{s['course_title']} · {s['start_time']}～{s['end_time']}",
            s['text'], s['url']) for s in result.get('segments', [])[:10]],
            note='' if result.get('segments') else '没有找到匹配片段。')
    if name in {'lookup_question', 'get_user_wrong_questions', 'search_similar_questions'}:
        rows = [result] if name == 'lookup_question' else result.get('questions', [])
        questions = []
        for row in rows[:10]:
            question = {k: row[k] for k in ('id', 'q_type', 'kp_name', 'options') if k in row}
            question['text'] = row.get('text', row.get('question_preview', ''))
            if name in {'lookup_question', 'get_user_wrong_questions'} and 'practice_status' not in row:
                question['answer'] = row.get('correct_answer', row.get('answer', ''))
            questions.append(question)
        titles = {'lookup_question': '题目与参考答案', 'get_user_wrong_questions': '我的错题',
                  'search_similar_questions': '同类题预览'}
        title = '练习题面' if name == 'lookup_question' and result.get('practice_status') else titles[name]
        return {'type': 'question_preview', 'payload': {'title': title, 'questions': questions}}
    if name == 'get_learning_sessions':
        return data_card('实际学习记录', [item(f"{s['started_at'][:16]} · {'听课' if s['kind'] == 'video' else '做题'}",
            f"{round(s['active_seconds'] / 60, 1)} 分钟") for s in result.get('sessions', [])[:10]],
            note=result.get('notes', ''))
    if name == 'get_exam_history':
        return data_card('我的考试记录', [item(e['created_at'][:10], f"{e['total_score']}/{e['max_score']}",
            f"/tests/results/{int(e['id'])}") for e in result.get('exams', [])[:10]],
            ('习题训练', '/tests'), '' if result.get('exams') else '暂无考试记录。')
    if name == 'get_user_weak_points':
        return data_card('薄弱知识点', [item(p['kp_name'], f"错答 {p['total_wrong']} 次")
            for p in result.get('weak_points', [])[:10]], note='' if result.get('weak_points') else '暂无可供分析的错题记录。')
    if name == 'search_knowledge_tree':
        return data_card('知识点查询', [item(p['name'], p.get('subject') or '未分类')
            for p in result.get('results', [])[:15]], note='' if result.get('results') else '没有找到匹配知识点。')
    if name == 'get_knowledge_difficulty_analysis':
        return data_card('Memorix 复习分析', [item(p['name'], f"难度 {p['avg_difficulty']} · 稳定性 {p['avg_stability']} 天")
            for p in result.get('knowledge_points', [])[:10]], note=result.get('summary', ''))
    if name == 'get_report_card':
        accuracy = result.get('last_accuracy')
        return data_card('学习报告', [item('已练题目', result.get('attempted_questions', 0)),
            item('最近正确率', f'{accuracy}%' if accuracy is not None else '暂无数据'),
            item('已掌握题目', result.get('mastered_count', 0))])
    return None

# Presentation is a separate read-only tool, never a free-form business operation.
INTERNAL_PATH = re.compile(r'/(?:courses|course/[1-9][0-9]*|tests(?:/results/[1-9][0-9]*|/session\?source=xiaoyu&preference=review_first)?|diagnostic|xiaoyu/knowledge-builder(?:/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?(?:\?project=[1-9][0-9]*(?:&create=1)?|\?create=1)|xiaoyu\?project=[1-9][0-9]*&learning_view=(?:proposal|knowledge))')


def _object(properties, required):
    return {'type': 'object', 'properties': properties, 'required': required, 'additionalProperties': False}


def _text(limit, minimum=1):
    return {'type': 'string', 'minLength': minimum, 'maxLength': limit}


def _array(items, limit, minimum=1):
    return {'type': 'array', 'items': items, 'minItems': minimum, 'maxItems': limit}


_NUMBER = {'type': 'number', 'minimum': -1000000, 'maximum': 1000000}
_POINT = _object({'x': _NUMBER, 'y': _NUMBER}, ['x', 'y'])
_RANGE = {**_array(_NUMBER, 2), 'minItems': 2}
_DIMENSION_HEADERS = {
    '对比维度', '比较维度', '维度', '对比项目', '比较项目',
    'dimension', 'comparison dimension', 'criterion', 'criteria', 'test', 'species',
    "student's step", 'student’s step',
}
VISUAL_SCHEMAS = {
    'latex_derivation': _object({'title': _text(120), 'steps': _array(_object({
        'latex': _text(2000), 'note': _text(500, 0)}, ['latex']), 12)}, ['title', 'steps']),
    'step_solution': _object({'title': _text(120), 'steps': _array(_object({
        'text': _text(1000), 'latex': _text(2000)}, ['text']), 12)}, ['title', 'steps']),
    'function_graph': _object({
        'title': _text(120), 'expressions': _array(_object({'label': _text(80),
            'points': _array(_POINT, 100, 2)}, ['points']), 3),
        'points': _array(_object({'x': _NUMBER, 'y': _NUMBER, 'label': _text(80)}, ['x', 'y']), 12, 0),
        'xRange': _RANGE, 'yRange': _RANGE, 'xLabel': _text(40), 'yLabel': _text(40),
    }, ['expressions']),
    'action_cards': _object({'title': _text(120), 'multi_separator': _text(4),
        'cards': _array(_object({'title': _text(120), 'description': _text(500, 0),
            'icon': {'type': 'string', 'enum': ['video', 'quiz', 'review', 'course', 'chart', 'plan', 'exam']},
            'priority': {'type': 'string', 'enum': ['high', 'normal', 'low']},
            'action': _object({'type': {'type': 'string', 'enum': ['reply', 'navigate']},
                'url': _text(1000, 0), 'label': _text(120),
                'reply_mode': {'type': 'string', 'enum': ['single', 'multi', 'acknowledge', 'input', 'rating']}},
                ['type', 'url', 'label'])}, ['title', 'description', 'icon', 'action']), 6)}, ['cards']),
    'concept_diagram': _object({
        'title': _text(120),
        'subtitle': _text(240, 0),
        'layout': {'type': 'string', 'enum': ['flow', 'hierarchy', 'cycle', 'compare']},
        'nodes': _array(_object({
            'id': _text(40), 'label': _text(80), 'detail': _text(240, 0),
            'badge': _text(40, 0), 'highlight': {'type': 'boolean'},
        }, ['id', 'label']), 8, 2),
        'edges': _array(_object({
            'from': _text(40), 'to': _text(40), 'label': _text(60, 0),
        }, ['from', 'to']), 10, 0),
    }, ['title', 'nodes']),
    'comparison_table': _object({
        'title': _text(120),
        'subtitle': _text(240, 0),
        # Accept one extra header at the boundary so an accidental dimension label can be removed.
        'columns': {**_array(_text(60), 6, 2),
                    'description': '仅填写“对比维度”右侧的 2 到 5 个数据列表头。'},
        'rows': _array(_object({
            'dimension': {**_text(80), 'description': '左侧“对比维度”列中的行名。'},
            'cells': {**_array(_text(240), 5, 2), 'description': '按 columns 的顺序填写，每列恰好一个单元格。'},
            'pitfall': _text(200, 0),
        }, ['dimension', 'cells']), 8, 1),
    }, ['title', 'columns', 'rows']),
    'storyboard': _object({
        'title': _text(120),
        'subtitle': _text(240, 0),
        'frames': _array(_object({
            'step': {'type': 'integer', 'minimum': 1, 'maximum': 10},
            'heading': _text(100),
            'board': _text(500),
            'formula': _text(600, 0),
            'takeaway': _text(240, 0),
            'pitfall': _text(240, 0),
        }, ['heading', 'board']), 6, 2),
    }, ['title', 'frames']),
}
PRESENTATION_TOOL = {'type': 'function', 'function': {
    'name': 'present_learning_visual',
    'description': '展示受控教学卡片：公式推导、分步解题、概念流程图(concept_diagram)、辨析对比表(comparison_table)、分步板书(storyboard)、有限采样点函数图或回复选项与站内导航。仅展示，不执行表达式，不代学生提交、写笔记或改变成绩。函数图每条曲线只提供2到100个有限坐标点，最多3条，不接受formula；导航只允许课程、习题、诊断，以及工具返回的知识结构和小宇路径确认站内路由。reply的url是回复文字，input模式可为空；input与rating每组只能有一张卡，rating的url必须为评分：{rating}。'
                   '对比表的 columns 只包含右侧数据列表头，左侧行名单独填 dimension，每行 cells 与 columns 等长。'
                   '参数顶层只允许type和payload，如{"type":"latex_derivation","payload":{"title":"恒等式","steps":[{"latex":"A=L+E","note":"简短说明"}]}}。',
    'parameters': _object({'type': {'type': 'string', 'enum': list(VISUAL_SCHEMAS)},
        'payload': {'oneOf': list(VISUAL_SCHEMAS.values())}}, ['type', 'payload']),
}}


def build_learning_visual(arguments):
    try:
        encoded = json.dumps(arguments, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode()) > 16384:
            raise ValueError()
        if next(Draft202012Validator(PRESENTATION_TOOL['function']['parameters']).iter_errors(arguments), None):
            raise ValueError()
        kind, payload = arguments['type'], arguments['payload']
        if next(Draft202012Validator(VISUAL_SCHEMAS[kind]).iter_errors(payload), None):
            raise ValueError()
        # No HTML or link commands may escape a formula into the Markdown renderer.
        if re.search(r'</?[A-Za-z][^>]*>|<![^>]*>|\\(?:href|url|html\w*)\b|(?:https?|javascript|data):', encoded, re.I):
            raise ValueError()
        if kind == 'function_graph':
            if any(payload[key][0] >= payload[key][1] for key in ('xRange', 'yRange') if key in payload):
                raise ValueError()
            if any(any(a['x'] >= b['x'] for a, b in zip(curve['points'], curve['points'][1:]))
                   for curve in payload['expressions']):
                raise ValueError()
        if kind == 'action_cards':
            modes = set()
            for card in payload['cards']:
                action = card['action']
                if action['type'] == 'navigate':
                    if 'reply_mode' in action or not INTERNAL_PATH.fullmatch(action['url']):
                        raise ValueError()
                else:
                    mode = action.get('reply_mode', 'single')
                    modes.add(mode)
                    if mode in {'input', 'rating'} and len(payload['cards']) != 1:
                        raise ValidationError({'arguments':
                            f'payload.cards 使用 {mode} 模式时只能有一张卡。保留单张卡重试；多个普通回复选项可使用 single 模式。'})
                    if mode == 'rating' and action['url'] != '评分：{rating}':
                        raise ValueError()
                    if not action['url'].strip() and mode != 'input':
                        raise ValueError()
            if len(modes) > 1:
                raise ValueError()
        # Copy only the validated JSON, never an unchecked model object or HTML.
        visual = json.loads(encoded)
        if kind == 'comparison_table':
            table = visual['payload']
            columns, rows = table['columns'], table['rows']
            if (columns[0].strip().lower() in _DIMENSION_HEADERS
                    and all(len(row['cells']) == len(columns) - 1 for row in rows)):
                table['columns'] = columns = columns[1:]
            if any(len(row['cells']) != len(columns) for row in rows):
                raise ValidationError({'arguments': '对比表每行的 cells 必须与 columns 等长，左侧维度单独填入 dimension。'})
        return visual
    except (ValueError, TypeError, KeyError):
        raise ValidationError({'arguments': '展示内容不符合受控格式、大小、采样点或站内链接限制。'})

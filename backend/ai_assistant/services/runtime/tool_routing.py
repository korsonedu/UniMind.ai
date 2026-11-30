"""Small model-visible groups; discovery only reveals already authorized tools."""
import re

from ai_engine.tool_router import classify_intent_keywords

from ai_assistant.services.learning_experiments import EXPERIMENT_BUILDERS, EXERCISE_REQUEST, VISUAL_DEMO_REQUEST
from .ulr_continuation import SHORT_ACCEPTANCES, short_reply


_DIAGRAM_REQUEST = re.compile(
    r"(?:画|绘制|生成|给我|做一张|改成|换成|改用|替换为|切换为)[^。！？；\n]{0,48}(?:图示|图解|示意图|图表|曲线|草图|图)"
    r"|\b(?:draw|sketch|plot|make|create|generate|give|show|illustrate|replace|switch)\b[^.!?\n]{0,35}"
    r"\b(?:diagram|figure|graph|chart|sketch|plot)\b"
    r"|\b(?:draw|sketch|plot)\s+(?:it|this|them)\b", re.I,
)
_TEXT_ONLY = re.compile(
    r"(?:只(?:用|要|写)|仅(?:用|需|限)).{0,4}(?:文字|文本|正文)|纯(?:文字|文本)"
    r"|\b(?:(?:text|words)[ -]only|only (?:in )?(?:text|words)|(?:just|in) (?:plain )?text)\b", re.I,
)
_DRAW_CLAUSE = re.compile(r"[!?;。！？；\n]+|\.(?!\d)|(?<!\d)[,，]|\b(?:but|instead)\s+(?=\w)|(?:但是|而是)", re.I)
_NO_DIAGRAM = re.compile(
    r"(?:不(?:要|用|必|需要)|别|无需).{0,5}(?:画|绘制|作图|图示|图表|示意图|配图|插图)"
    r"|\b(?:do not|don['’]t|never|no need to)\s+(?:draw|sketch|plot|generate|make|show|include|use)\b"
    r"[^.!?\n]{0,35}\b(?:diagram|figure|graph|chart|sketch|plot|it|this|them)s?\b"
    r"|\b(?:no|without)\s+(?:(?:a|an|any)\s+)?(?:diagram|figure|graph|chart|sketch|plot)s?\b", re.I,
)
_AFTER_TEXT = re.compile(r"\b(?:then|afterwards)\b|(?:再|然后)", re.I)
DRAWING_TOOLS = EXPERIMENT_BUILDERS | {'present_learning_visual'}


def blocks_visuals(message):
    """Use the current request to keep explicitly excluded visuals out of the turn."""
    if mode := _TEXT_ONLY.search(message):
        # A request can deliberately scope text-only to the first part of a turn.
        clauses = _AFTER_TEXT.split(message[mode.end():])[1:]
    elif _NO_DIAGRAM.search(message):
        clauses = _DRAW_CLAUSE.split(message)
    else:
        return False
    return not any(_DIAGRAM_REQUEST.search(clause) and not _NO_DIAGRAM.search(clause) for clause in clauses)


GROUPS = {
    'workbench': ('项目资料', '检索和阅读本轮选中的项目资料。',
                  ('search_workbench_sources', 'read_workbench_source_chunks')),
    'recall': ('继续学习与回顾', '找回学习记忆，并按来源读取旧问答、讲稿、作答、错题或复习记录。',
               ('recall_learning', 'read_learning_source')),
    'project': ('目标学习与跟进', '读取当前项目；规划阶段、查公开资源、记录实际学习反馈、调整与主动跟进。', (
        'read_learning_project', 'plan_learning_project', 'record_learning_progress',
        'set_learning_followup', 'find_learning_resources', 'manage_learning_resources', 'manage_learning_strategies')),
    'knowledge': ('知识地图与证据路径', '组织带来源知识单元、有向前置关系与目标深度；登记检查任务并更新贝叶斯证据。', (
        'read_learning_project', 'manage_learning_knowledge', 'manage_learning_tasks', 'plan_learning_project', 'record_learning_progress',
        'manage_learning_resources', 'find_learning_resources')),
    'tasks': ('项目任务与成果复盘', '规划可开始的阶段并准备本人项目开放任务或题库练习，读取原作答、评价标准和结果，安排补救与换题检验。无需先建知识地图。', (
        'read_learning_project', 'manage_learning_tasks', 'record_learning_progress', 'set_learning_followup',
        'get_practice_questions', 'lookup_question', 'plan_learning_project')),
    'interactive': ('交互讲题', '取题并编写交互实验，在同一分组内完成题目讲解和可操作实验。', (
        'get_practice_questions', 'lookup_question', 'search_knowledge_tree', 'compose_learning_component',
        'build_learning_experiment', 'read_learning_experiment', 'read_session_tool')),
    'authoring': ('编写交互与计算工具', '当用户想亲手操作内容、改变条件并观察结果，或修订这种演示时使用；无需用户说出工具或卡片名称。也可注册会话计算工具。', (
        'compose_learning_component', 'build_learning_experiment', 'read_learning_experiment',
        'register_session_tool', 'read_session_tool')),
    'presentation': ('教学图示与互动卡片', '按需展示函数图、教学图表或互动卡片；公式、推导与计算步骤写在正文。', ('present_learning_visual',)),
    'resources': ('课程与知识来源', '查课程、视频讲稿、文章及知识点。', (
        'search_courses', 'search_asr', 'search_articles', 'read_web_article', 'search_knowledge_tree')),
    'practice': ('题目与复习', '查错题、题目、到期复习、练习题和同类题，准备首次诊断作答卡。', (
        'get_user_wrong_questions', 'lookup_question', 'get_due_reviews',
        'get_practice_questions', 'search_similar_questions', 'search_knowledge_tree', 'run_diagnostic')),
    'progress': ('学习进度与结果', '查实际学习时段、统计、最近练习、历史成绩和学习概况。', (
        'get_learning_stats', 'get_learning_sessions', 'get_recent_practice_result',
        'get_exam_history', 'get_report_card', 'get_knowledge_mastery_map')),
    'mastery': ('掌握度与薄弱点', '查掌握图谱、薄弱知识点、Memorix 分析和到期复习。', (
        'search_knowledge_tree', 'get_user_weak_points', 'get_knowledge_mastery_map',
        'get_knowledge_difficulty_analysis', 'get_due_reviews', 'get_learning_stats')),
}


def grouped_tools(allowed, message, recent_messages=None, project=False, *, attached_visual=False, block_visuals=False):
    if (recent_messages and len(recent_messages) >= 2
            and recent_messages[-2]['role'] == 'user' and recent_messages[-1]['role'] == 'assistant'
            and short_reply(message) in SHORT_ACCEPTANCES):
        # This only selects tools to show. The model still receives the actual reply and its context.
        message = recent_messages[-2]['content']
    diagram_request = _DIAGRAM_REQUEST.search(message)
    block_visuals = block_visuals or blocks_visuals(message)
    definitions = {t['function']['name']: t for t in allowed}
    if block_visuals:
        for name in DRAWING_TOOLS:
            definitions.pop(name, None)
    groups = {key: {'title': title, 'description': description,
                   'tools': [definitions[name] for name in names if name in definitions]}
              for key, (title, description, names) in GROUPS.items()}
    groups = {key: group for key, group in groups.items() if group['tools']}
    can_build = EXPERIMENT_BUILDERS & definitions.keys()
    if not can_build:
        groups.pop('interactive', None)
        if 'authoring' in groups:
            groups['authoring'].update(title='会话计算工具与实验读取',
                description='读取已有实验，或注册和读取当前对话的会话计算工具。')
    if 'read_session_tool' in definitions:
        groups['session'] = {'title': '当前对话的计算工具', 'description': '调用本对话已经注册的计算工具，或读取源码和版本。',
            'tools': [definitions['read_session_tool'], *[tool for name, tool in definitions.items() if name.startswith('session_')]]}
    mcp_tools = [tool for name, tool in definitions.items() if name.startswith('mcp__')]
    if mcp_tools:
        groups['external_mcp'] = {
            'title': '已连接的外部工具 (MCP)',
            'description': '调用学生在设置中连接的外部 MCP 工具（如 Notion、Obsidian、GitHub、网盘、飞书、Zotero、Anki 等）。',
            'tools': mcp_tools,
        }
    intent = classify_intent_keywords(message, recent_messages, bot_type='planner')
    initial = {'resource': 'resources', 'learning_sessions': 'progress', 'analysis': 'progress',
               'planning': 'mastery', 'quiz': 'practice', 'error_review': 'practice',
               'qa': 'practice', 'grading': 'practice', 'coach': 'progress'}.get(intent, '')
    if any(word in message for word in ('薄弱', '掌握率', '掌握度', '难度分析', '稳定性')):
        initial = 'mastery'
    if any(word in message for word in ('诊断', '初始评估')):
        initial = 'practice'
    exercise_request = EXERCISE_REQUEST.search(message)
    if 'authoring' in groups and not exercise_request and any(word in message for word in ('计算工具', '会话工具', '交互实验', '注册工具')):
        initial = 'authoring'
    if 'interactive' in groups and not exercise_request and '交互' in message and '题' in message:
        initial = 'interactive'
    if project and any(word in message for word in ('知识地图', '知识单元', '先修', '贝叶斯', '证据路径', '学习路径', '知识结构', '图谱', 'learning path', 'knowledge graph')):
        initial = 'knowledge'
    if project and initial not in ('interactive', 'authoring', 'presentation', 'practice', 'knowledge', 'progress'):
        initial = 'project'
    if any(word in message for word in ('学习目标', '阶段计划', '跟进', '暂停学习', '恢复学习', '学习安排')):
        initial = 'project'
    if project and initial not in ('interactive', 'authoring', 'presentation', 'knowledge') and any(word in message for word in ('任务', '原作答', '评价', '成果', '复盘', '补救', '复测', '提交')):
        initial = 'tasks'
    if can_build and not exercise_request and VISUAL_DEMO_REQUEST.search(message):
        initial = 'interactive' if '题' in message else 'authoring'
    if 'external_mcp' in groups and not exercise_request and any(word in message.lower() for word in (
        'notion', 'obsidian', 'github', 'google drive', 'onedrive', 'dropbox', 'zotero', 'anki',
        '飞书', '钉钉', '语雀', 'flomo', 'readwise', '外部工具', 'mcp',
    )):
        initial = 'external_mcp'
    if 'recall' in groups and any(word in message.lower() for word in (
        '上次学', '上次讲', '之前学', '之前讲', '接着学', '接着上次', '学习记忆', 'continue studying', 'last session',
        '上次聊', '之前聊', '上次说', '上次提到', '对话历史', 'earlier conversation', 'previous conversation',
        'past conversation', 'conversation history', 'what we discussed',
    )):
        initial = 'recall'
    if 'read_web_article' in definitions and 'https://' in message:
        initial = 'resources'
    elif 'workbench' in groups and not project and initial not in ('interactive', 'authoring', 'recall', 'external_mcp'):
        initial = 'workbench'
    initial = initial if initial in groups else ''
    selected = list(groups[initial]['tools']) if initial else []
    if intent == 'general' and initial in ('', 'project') and can_build:
        # Keep a first-round choice for open-ended goals within the eight-tool budget.
        builders = [tool for name, tool in definitions.items() if name in EXPERIMENT_BUILDERS]
        selected = [*selected[:7 - len(builders)], *builders]
    if (attached_visual or diagram_request) and (visual := definitions.get('present_learning_visual')):
        # Retain the current task tools within the first-call tool budget.
        selected = [visual, *[tool for tool in selected if tool != visual][:6]]
    if groups:
        selected.append({'type': 'function', 'function': {
            'name': 'find_learning_tools',
            'description': '需要的学习能力不在当前工具中时，选择一个分组。它会替换当前分组；其他已取得的结果继续可用。' +
                           '；'.join(f"{key}：{group['description']}" for key, group in groups.items()),
            'parameters': {'type': 'object', 'properties': {'group': {'type': 'string', 'enum': list(groups)}},
                           'required': ['group'], 'additionalProperties': False},
        }})
    return selected, groups, initial
